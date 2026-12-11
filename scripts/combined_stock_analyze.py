#!/usr/bin/env python3
"""combined_stock_analysis 技术分析与增强模块。

包含：
- analyze_candidates: 对候选股票做技术分析
- attach_kronos: 批量跑 Kronos 预测
- _build_eval_records: 构建回测记录（从 research DB 历史信号）
- _lookup_signal: 查询某 job 中某 ticker 的历史信号
- attach_backtest: 逐只单股回测
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from loguru import logger

from scripts._utils import normalize_ticker_key
from scripts.combined_stock_models import BacktestView, StockCandidate
from scripts.daily_analysis import analyze_stock
from trade_krono_cli.cache import get_cache
from trade_krono_cli.eval_data import EvalRecord
from trade_krono_cli.research_db import ResearchDatabase

# 技术分析为 I/O 密集（缓存读取 + fuyao/akshare 网络调用），线程池并行收益显著
TA_ANALYZE_WORKERS = 2


def _analyze_one(cand: StockCandidate, date_str: str) -> StockCandidate | None:
    """分析单只候选；无数据返回 None（供线程池调用）。

    优先复用 ta_cache 中已落盘的 TA 分析结果（由 daily_analysis/whitelist 写入）：
    命中时跳过 analyze_stock，避免重复的 K 线/估值网络调用；未命中再现场分析。
    """
    ticker = normalize_ticker_key(cand.code)
    try:
        cached = get_cache().get_ta(ticker, date_str)
    except Exception as e:  # 缓存读取失败不应阻断现场分析
        logger.debug(f"  {cand.code} TA 缓存读取失败，现场分析: {e}")
        cached = None
    if cached is not None:
        # 剔除缓存元数据，保持 cand.analysis 与 analyze_stock 输出 schema 一致
        cached = dict(cached)
        cached.pop("_cache_version", None)
        cached.pop("_cache_created", None)
        cand.analysis = cached
        logger.debug(f"  {cand.code} 复用 TA 缓存（date={date_str}），跳过重复分析")
        return cand
    try:
        res = analyze_stock(ticker, end_date=date_str)
    except Exception as e:  # 单只失败不阻断整体
        logger.warning(f"  {cand.code} 技术分析异常: {type(e).__name__}: {e}")
        return None
    if res.get("status") != "ok":
        logger.debug(f"  {cand.code} 无数据，跳过")
        return None
    cand.analysis = res
    return cand


def analyze_candidates(
    cands: list[StockCandidate], date_str: str, max_analyze: int
) -> list[StockCandidate]:
    """对候选做技术分析，仅保留有数据且评分较高的，按命中数+分数排序。

    线程池并行执行（I/O 密集：缓存读取 + fuyao/akshare 网络调用），
    相比串行可显著缩短多候选场景的总耗时。
    """
    analyzed: list[StockCandidate] = []
    if not cands:
        return analyzed

    targets = cands[:max_analyze]
    if len(targets) == 1:
        # 单只无需线程池开销
        one = _analyze_one(targets[0], date_str)
        if one is not None:
            analyzed.append(one)
    else:
        with ThreadPoolExecutor(max_workers=min(TA_ANALYZE_WORKERS, len(targets))) as pool:
            futures = {pool.submit(_analyze_one, c, date_str): c for c in targets}
            for future in as_completed(futures):
                cand = futures[future]
                try:
                    result = future.result()
                except Exception as e:  # 线程内未捕获异常兜底
                    logger.warning(f"  {cand.code} 技术分析线程异常: {e}")
                    continue
                if result is not None:
                    analyzed.append(result)

    analyzed.sort(key=lambda x: -x.rank_score)
    return analyzed


def attach_kronos(cands: list[StockCandidate], date_str: str) -> int:
    """对候选批量跑 Kronos 预测，写回 cand.kronos，返回成功填充数量。

    懒加载 KronosSession（此时才导入/加载模型），批量预测走缓存+分批+降级；
    任何异常均不阻断主流程（log warning 后返回已填充数量）。
    """
    if not cands:
        return 0
    try:
        from trade_krono_cli.models.kronos_session import KronosSession  # noqa: PLC0415

        tickers = [normalize_ticker_key(c.code) for c in cands]
        session = KronosSession()
        results = session.runner.predict_batch(tickers, date_str)
        by_ticker = {r.ticker: r for r in results}
        n_ok = 0
        for cand in cands:
            res = by_ticker.get(normalize_ticker_key(cand.code))
            if res is not None and not res.error:
                cand.kronos = res
                n_ok += 1
        logger.info(f"🧠 Kronos 预测完成：{n_ok}/{len(cands)} 只成功")
        return n_ok
    except Exception as e:
        logger.warning(f"Kronos 预测整体失败（不影响推送）: {type(e).__name__}: {e}")
        return 0


def _build_eval_records(ticker: str, date_str: str, days: int, horizon: int) -> list[EvalRecord]:
    """从 research DB 读取该 ticker 近 days 天的历史信号，构造 EvalRecord 列表。

    信号经 `_lookup_signal` 合并 `ta_analysis` 与 `signals` 两表（Kronos 字段仅
    `signals` 表有，TA 信号优先 `ta_analysis`，二者任一可用即视为该 job 有信号）。
    复用 eval_data 的价格获取（±5 日回退）与成本扣减；无信号 / 无价格时跳过该 job。
    按 (job, ticker) 粒度取每个 job 的信号，同一天多 job 仅保留首个实际产出记录的
    job —— 日期去重在信号与入场/出场价校验全部通过后才标记，避免同天首个 job
    缺价格时把后续 job 一并跳过。
    """
    from trade_krono_cli.eval_data import (  # noqa: PLC0415
        apply_roundtrip_cost,
        calc_return,
        get_close_price,
    )
    from trade_krono_cli.research_db import get_research  # noqa: PLC0415

    research = get_research()
    jobs = research.list_jobs(limit=2000)
    window_start = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=days)).strftime(
        "%Y-%m-%d"
    )
    norm_ticker = normalize_ticker_key(ticker)

    records: list[EvalRecord] = []
    seen_keys: set[tuple[str, str]] = set()
    for job in jobs:
        job_date = str(job.get("date") or "")
        if not job_date or job_date < window_start or job_date > date_str:
            continue
        job_id = str(job.get("job_id") or "")
        if not job_id:
            continue
        # 按 (job, ticker) 粒度去重：同一天不同 job 的同一只股票各自保留一条记录
        dedup_key = (job_id, norm_ticker)
        if dedup_key in seen_keys:
            continue

        sig = _lookup_signal(research, job_id, norm_ticker)
        if sig is None:
            continue
        if sig["has_error"]:
            continue

        entry_price = get_close_price(norm_ticker, job_date)
        if entry_price is None or entry_price <= 0:
            continue
        exit_date = (datetime.strptime(job_date, "%Y-%m-%d") + timedelta(days=horizon)).strftime(
            "%Y-%m-%d"
        )
        exit_price = get_close_price(norm_ticker, exit_date)
        if exit_price is None or exit_price <= 0:
            continue

        # 仅在信号与价格校验全部通过后标记已处理，避免重复产出同一 (job, ticker) 的记录
        seen_keys.add(dedup_key)

        gross = calc_return(entry_price, exit_price)
        net = apply_roundtrip_cost(gross, 17.0)
        pred_dir = sig["kronos_direction"]
        pred_ret = sig["kronos_change"]
        actual_dir = "UP" if net > 1.0 else ("DOWN" if net < -1.0 else "FLAT")
        is_correct = bool(pred_dir) and pred_dir != "FLAT" and pred_dir == actual_dir
        error = (float(pred_ret) - gross) if isinstance(pred_ret, (int, float)) else 0.0

        records.append(
            EvalRecord(
                ticker=norm_ticker,
                eval_date=job_date,
                horizon_days=horizon,
                pred_direction=pred_dir,
                pred_return_pct=(float(pred_ret) if isinstance(pred_ret, (int, float)) else None),
                actual_return_pct=round(net, 4),
                actual_direction=actual_dir,
                is_direction_correct=is_correct,
                error_pct=round(error, 4),
                ta_signal=sig["ta_signal"],
                composite_score=(
                    float(sig["composite_score"])
                    if isinstance(sig["composite_score"], (int, float))
                    else None
                ),
            ),
        )
    return records


def _lookup_signal(research: ResearchDatabase, job_id: str, norm_ticker: str) -> dict | None:
    """取某 job 中某 ticker 的历史信号，统一为内部字段。

    合并 `ta_analysis`（独立分析脚本写入）与 `signals`（pipeline 写入）两来源：
    - `ta_signal`：优先取 `ta_analysis.signal`，缺失时取 `signals.ta_signal`
    - `kronos_direction` / `kronos_change`：仅 `signals` 表有，`ta_analysis` 无此字段
    - `has_error`：仅当 `ta_analysis` 有错/缺失 **且** `signals` 双字段皆错/缺失 时为 True（两源均不可用才跳过）
    统一字段：ta_signal / kronos_direction / kronos_change / composite_score / has_error。
    """
    # 查 ta_analysis：仅有 TA 信号，无 Kronos 字段
    ta_sig: dict | None = None
    norm_sig = next(
        (
            s
            for s in research.get_ta_by_job(job_id)
            if normalize_ticker_key(str(s.get("ticker") or "")) == norm_ticker
        ),
        None,
    )
    if norm_sig is not None:
        ta_sig = norm_sig

    # 查 signals：含完整 Kronos 字段
    sig: dict | None = None
    norm_sig2 = next(
        (
            s
            for s in research.get_signals_by_job(job_id)
            if normalize_ticker_key(str(s.get("ticker") or "")) == norm_ticker
        ),
        None,
    )
    if norm_sig2 is not None:
        sig = norm_sig2

    if ta_sig is None and sig is None:
        return None

    ta_error = bool(ta_sig.get("error")) if ta_sig else True
    both_errors = bool(sig.get("ta_error")) and bool(sig.get("kronos_error")) if sig else True
    has_error = ta_error and both_errors

    return {
        "ta_signal": (ta_sig.get("signal") if ta_sig else None)
        or (sig.get("ta_signal") if sig else None),
        "kronos_direction": (sig.get("kronos_direction") or None) if sig else None,
        "kronos_change": sig.get("kronos_change") if sig else None,
        "composite_score": sig.get("composite_score") if sig else None,
        "has_error": has_error,
    }


def attach_backtest(
    cands: list[StockCandidate], date_str: str, days: int = 90, horizon: int = 5
) -> int:
    """逐只读取该 ticker 的历史信号并跑单股回测，写回 cand.backtest。

    返回成功填充数量（含「无信号」降级为 available=False 的也计入尝试，
    实际填充 available=True 的数量）。任何异常不阻断主流程。
    """
    if not cands:
        return 0
    n_ok = 0
    for cand in cands:
        try:
            from trade_krono_cli.prediction_eval_backtest import run_backtest  # noqa: PLC0415

            eval_records = _build_eval_records(cand.code, date_str, days, horizon)
            if not eval_records:
                cand.backtest = BacktestView(
                    horizon_days=horizon, window_days=days, available=False
                )
                continue
            bt = run_backtest(eval_records, rebal_mode="fixed_horizon", fixed_horizon=horizon)
            metrics = bt.metrics or {}
            has_signal_history = bool(eval_records)
            # 无成交时不展示绩效指标（0.0 是有效值，不能用 `or None` 兜底）
            has_trades = bt.n_trades > 0

            def _metric(key: str, _metrics: dict = metrics, _ok: bool = has_trades) -> float | None:
                if not _ok:
                    return None
                value = _metrics.get(key)
                return float(value) if isinstance(value, (int, float)) else None

            cand.backtest = BacktestView(
                total_return_pct=bt.total_return_pct if has_signal_history else None,
                sharpe_ratio=_metric("sharpe_ratio"),
                max_drawdown_pct=_metric("max_drawdown_pct"),
                win_rate_pct=_metric("win_rate_pct"),
                n_trades=bt.n_trades,
                n_signals=len(eval_records),
                horizon_days=horizon,
                window_days=days,
                available=has_signal_history,
            )
            if has_signal_history:
                n_ok += 1
        except Exception as e:
            logger.warning(f"  {cand.code} 历史回测失败: {type(e).__name__}: {e}")
            cand.backtest = BacktestView(horizon_days=horizon, window_days=days, available=False)
    logger.info(f"📈 历史回测完成：{n_ok}/{len(cands)} 只成功")
    return n_ok
