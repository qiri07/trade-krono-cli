"""scripts.universe.snapshot — 股票池快照构建、读写与过滤。

职责：
- 构建统一前置股票池快照（build_universe）
- 快照原子写入与读取（save_universe / load_universe / _read_snapshot）
- 基于快照的交集过滤（apply_universe_filter / consume_universe / load_universe_tickers）
- 路径解析（universe_path / resolve_universe_file）
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, cast  # 快照/元数据字典值类型混杂，Any 为合理

from loguru import logger

from scripts._utils import (
    expected_trading_day,
    get_cache_db_path,
    get_sqlite_conn,
    load_metadata_index,
    market_key,
)

from .constants import (
    REASON_LABELS,
    UNIVERSE_FILE_ENV,
    UNIVERSE_FILE_PREFIX,
    UNIVERSE_MAX_AGE_DAYS,
)
from .financial import _fetch_financial_metrics, _fetch_quotes
from .kline import _read_kline_metrics
from .models import TickerMetrics, UniverseRules
from .screen import _classify_industry_camp, _listing_days_from_meta, evaluate_ticker

# 逐只读 K 线的并发度：SQLite BLOB 读取 + pickle 反序列化为主要成本，
# 8 线程在 WAL 模式下可并行读（每线程独立连接）。
_KLINE_WORKERS = 8


def build_universe(
    date_str: str | None = None,
    *,
    rules: UniverseRules | None = None,
    quotes: dict[str, Any] | None = None,
    metadata: dict[str, dict[str, object]] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """构建统一前置股票池快照。

    Args:
        date_str: 分析日期（YYYY-MM-DD），缺省为最近交易日。
        rules: 过滤阈值，缺省使用模块默认值（市值 20 亿等）。
        quotes: 可注入的实时行情（``ticker -> RealtimeQuote``），便于测试；
            ``None`` 时通过腾讯批量行情拉取。
        metadata: 元数据索引，缺省 :func:`load_metadata_index`。
        db_path: 缓存数据库路径，缺省 :func:`get_cache_db_path`。

    Returns:
        可直接写盘的快照字典（date / rules / universe / rejected / stats）。
    """
    rules = rules or UniverseRules()
    date_str = date_str or expected_trading_day()
    metadata = metadata if metadata is not None else load_metadata_index()
    db_path = str(db_path or get_cache_db_path())

    conn = get_sqlite_conn(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT ticker FROM kline_cache").fetchall()
        all_tickers = sorted(str(r[0]) for r in rows)

        rejected: dict[str, list[str]] = {}
        a_tickers: list[str] = []
        for ticker in all_tickers:
            key = market_key(ticker)
            if key in ("hk", "bse", "etf"):
                rejected.setdefault(key, []).append(ticker)
            elif key == "a":
                a_tickers.append(ticker)
            else:
                rejected.setdefault("invalid_code", []).append(ticker)

        logger.info(
            f"📊 前置股票池：缓存 {len(all_tickers)} 只，A股候选 {len(a_tickers)} 只，"
            f"按市场剔除 港股 {len(rejected.get('hk', []))} / 北交所 {len(rejected.get('bse', []))}"
            f" / ETF {len(rejected.get('etf', []))}"
            f" / 无效代码 {len(rejected.get('invalid_code', []))}"
        )

        if quotes is None:
            quotes = _fetch_quotes(a_tickers)

        # 启用分行业筛选时，第一轮仅跑硬门槛；财务数据获取后再跑行业细筛
        rules_hard = replace(rules, enable_industry_screen=False)

        metrics_map: dict[str, TickerMetrics] = {}
        st_flags: dict[str, bool] = {}

        def _process_one(ticker: str) -> tuple[str, TickerMetrics, bool]:
            """单只股票：读 K 线指标 + 合并行情/元数据 + 硬门槛判定（线程安全）。"""
            km = _read_kline_metrics(ticker, str(db_path), date_str)
            meta = metadata.get(ticker) or metadata.get(ticker.split(".")[-1]) or {}
            if not isinstance(meta, dict):
                meta = {}
            quote = quotes.get(ticker)
            name = str(getattr(quote, "name", "") or meta.get("name") or "").strip()
            # 行业：优先来自元数据，缺失时尝试从行情/元数据补全
            industry = str(meta.get("industry") or "").strip() or None
            is_st = bool(meta.get("is_st"))
            m = TickerMetrics(
                ticker=ticker,
                name=name,
                industry=industry,
                bars=int(cast("int", km["bars"])),
                last_date=str(km["last_date"]),
                close=cast("float | None", km["close"]),
                avg_amount_20d=cast("float | None", km["avg_amount_20d"]),
                suspension_days_30d=int(cast("int", km["suspension_days_30d"])),
                market_cap_yi=(
                    float(quote.market_cap)
                    if quote is not None and getattr(quote, "market_cap", None) is not None
                    else None
                ),
                pe_ttm=(
                    float(quote.pe)
                    if quote is not None and getattr(quote, "pe", None) is not None
                    else None
                ),
                pb=(
                    float(quote.pb)
                    if quote is not None and getattr(quote, "pb", None) is not None
                    else None
                ),
                turnover=(
                    float(quote.turnover)
                    if quote is not None and getattr(quote, "turnover", None) is not None
                    else None
                ),
                listing_days=_listing_days_from_meta(meta, date_str),
            )
            m.reasons = evaluate_ticker(
                m, date_str, rules_hard, is_st=is_st
            )
            return ticker, m, is_st

        # K 线读取（SQLite BLOB 反序列化）是主要成本，8 线程并行；
        # ex.map 保持输入顺序，结果确定性不变。kline_share 的 SQLite
        # 读取在锁外执行，并发安全（WAL + busy_timeout + 每线程独立连接）。
        with ThreadPoolExecutor(max_workers=_KLINE_WORKERS) as ex:
            for ticker, m, is_st in ex.map(_process_one, a_tickers):
                metrics_map[ticker] = m
                st_flags[ticker] = is_st

        # ── 分行业财务筛选：仅对硬门槛通过的候选获取财务指标 ───────────
        if rules.enable_industry_screen:
            candidates = [t for t, m in metrics_map.items() if not m.reasons]
            if candidates:
                financial_data = _fetch_financial_metrics(candidates, date_str)
                for ticker, data in financial_data.items():
                    m = metrics_map[ticker]
                    m.pe_ttm = data.get("pe_ttm", m.pe_ttm)
                    m.pb = data.get("pb", m.pb)
                    m.pcf_ttm = data.get("pcf_ttm", m.pcf_ttm)
                    m.ps_ttm = data.get("ps_ttm", m.ps_ttm)
                    m.pe_percentile_5y = data.get("pe_percentile_5y")
                    m.pb_percentile_5y = data.get("pb_percentile_5y")
                    m.debt_to_asset = data.get("debt_to_asset")
                    m.roe_median_5y_10y = data.get("roe_median_5y_10y")
                    m.net_profit = data.get("net_profit")
                    m.parent_net_profit = data.get("parent_net_profit")
                    m.net_profit_3y_all_positive = data.get(
                        "net_profit_3y_all_positive"
                    )
                    m.operating_cashflow_3y_sum_positive = data.get(
                        "operating_cashflow_3y_sum_positive"
                    )
                    m.dividend_3y_consecutive = data.get("dividend_3y_consecutive")
                    # 行业：财务数据（yjbb/baostock）已带行业时覆盖元数据
                    # 行业（metadata 行业字段长期为空，财务缓存覆盖 ~99%）
                    if data.get("industry"):
                        m.industry = data["industry"]
                    m.industry_camp = _classify_industry_camp(m.industry)
                    m.reasons = evaluate_ticker(
                        m, date_str, rules, is_st=st_flags[ticker]
                    )
    finally:
        conn.close()

    universe: list[str] = []
    for ticker, m in metrics_map.items():
        if m.passed:
            universe.append(ticker)
        else:
            for reason in m.reasons:
                rejected.setdefault(reason, []).append(ticker)

    missing_market_cap = sum(
        1 for m in metrics_map.values() if m.market_cap_yi is None
    )
    missing_liquidity = sum(1 for m in metrics_map.values() if m.avg_amount_20d is None)

    rejected_stats: dict[str, int] = {
        k: len(v) for k, v in sorted(rejected.items(), key=lambda x: -len(x[1]))
    }

    stats: dict[str, object] = {
        "cached_tickers": len(all_tickers),
        "a_candidates": len(a_tickers),
        "passed": len(universe),
        "rejected_total": len(a_tickers) - len(universe),
        "rejected": rejected_stats,
        "missing_market_cap": missing_market_cap,
        "missing_liquidity": missing_liquidity,
    }

    logger.info(
        f"✅ 前置股票池：通过 {len(universe)}/{len(a_tickers)} 只"
        f"（剔除 {len(a_tickers) - len(universe)} 只）"
    )
    for reason, count in rejected_stats.items():
        if count:
            logger.info(f"    · {REASON_LABELS.get(reason, reason)}: {count} 只")
    if missing_market_cap:
        logger.warning(
            f"⚠️  {missing_market_cap} 只缺少总市值（行情缺失，未剔除；"
            f"如需强制剔除请加 --require-market-cap）"
        )

    return {
        "date": date_str,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rules": rules.to_dict(),
        "universe": universe,
        "rejected": rejected,
        "stats": stats,
        "metrics": {t: m.to_dict() for t, m in metrics_map.items()},
    }


# ─────────────────────────────────────────────────────────────────────────────
# 快照读写 / 供各选股脚本调用
# ─────────────────────────────────────────────────────────────────────────────


def universe_path(date_str: str) -> Path:
    """返回指定日期的股票池快照路径。"""
    from trade_krono_cli.config import get_settings  # noqa: PLC0415

    results_dir = Path(get_settings().results_dir)
    return results_dir / f"{UNIVERSE_FILE_PREFIX}{date_str.replace('-', '')}.json"


def save_universe(snapshot: dict[str, Any], path: Path | None = None) -> Path:
    """把快照写入 ``outputs/results/universe_YYYYMMDD.json``（原子写）。"""
    target = path or universe_path(str(snapshot["date"]))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    logger.info(f"💾 股票池快照已写入: {target}")
    return target


def load_universe(
    date_str: str | None = None,
    *,
    max_age_days: int = UNIVERSE_MAX_AGE_DAYS,
) -> dict[str, Any] | None:
    """读取股票池快照（指定日期缺失时回退到最近 ``max_age_days`` 天内的文件）。

    Args:
        date_str: 目标日期（YYYY-MM-DD），缺省为最近交易日。
        max_age_days: 允许回退的最大天数（周末/节假日/手动重放）。

    Returns:
        快照字典；找不到时返回 None。
    """
    date_str = date_str or expected_trading_day()
    exact = universe_path(date_str)
    if exact.exists():
        return _read_snapshot(exact)

    from trade_krono_cli.config import get_settings  # noqa: PLC0415

    results_dir = Path(get_settings().results_dir)
    candidates = sorted(results_dir.glob(f"{UNIVERSE_FILE_PREFIX}*.json"), reverse=True)
    try:
        target_ts = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        target_ts = datetime.now()
    for path in candidates:
        stamp = path.stem.removeprefix(UNIVERSE_FILE_PREFIX)
        try:
            age = abs((target_ts - datetime.strptime(stamp, "%Y%m%d")).days)
        except ValueError:
            continue
        if age <= max_age_days:
            snapshot = _read_snapshot(path)
            if snapshot is not None:
                logger.debug(f"使用 {path.name} 作为 {date_str} 的前置股票池")
                return snapshot
    return None


def _read_snapshot(path: Path) -> dict[str, Any] | None:
    """读取并校验快照文件（损坏时返回 None）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(f"⚠️  股票池快照读取失败（{path}）: {exc}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("universe"), list):
        logger.warning(f"⚠️  股票池快照格式异常: {path}")
        return None
    return data


def _universe_from_snapshot(
    tickers: list[str],
    snapshot: dict[str, Any],
    *,
    label: str = "",
    keep_hk: bool = True,
) -> list[str]:
    """基于已加载的快照对 tickers 做 6 位裸代码交集过滤（不再二次读盘）。"""
    allowed = {t.split(".")[-1] for t in snapshot.get("universe", [])}
    reasons_by_ticker: dict[str, str] = {}
    for reason, codes in (snapshot.get("rejected") or {}).items():
        for code in codes:
            reasons_by_ticker.setdefault(str(code), reason)

    kept: list[str] = []
    dropped: dict[str, int] = {}
    for ticker in tickers:
        key = market_key(ticker)
        if key == "hk" and keep_hk:
            kept.append(ticker)
            continue
        bare = ticker.split(".")[-1]
        if bare in allowed:
            kept.append(ticker)
            continue
        reason = reasons_by_ticker.get(ticker) or reasons_by_ticker.get(bare) or key
        dropped[reason] = dropped.get(reason, 0) + 1

    if dropped:
        detail = "、".join(
            f"{REASON_LABELS.get(r, r)} {n} 只"
            for r, n in sorted(dropped.items(), key=lambda x: -x[1])
        )
        logger.info(
            f"🧹 [{label}] 股票池快照过滤：{len(tickers)} → {len(kept)} 只（剔除 {detail}）"
        )
    else:
        logger.info(f"🧹 [{label}] 股票池快照过滤：{len(tickers)} 只全部通过")
    return kept


def apply_universe_filter(
    tickers: list[str],
    date_str: str | None = None,
    *,
    label: str = "",
    keep_hk: bool = True,
    strict: bool = False,
) -> list[str]:
    """把股票列表与当日前置股票池求交集（单步/离线回退入口）。

    快照缺失时默认原样返回（灰度回退），``strict=True`` 时抛 ``FileNotFoundError``。
    流程内默认走 :func:`consume_universe`（L3 一次产出，下游直接消费快照）。

    Args:
        tickers: 待过滤的 ticker 列表（带前缀或 6 位裸代码均可）。
        date_str: 分析日期，缺省为最近交易日。
        label: 日志标签（脚本名）。
        keep_hk: 是否保留港股（港股无 A 股 ST/停牌口径，白名单分析仍需）。
        strict: 快照缺失时是否报错。

    Returns:
        过滤后的 ticker 列表（保持原顺序）。
    """
    snapshot = load_universe(date_str)
    if snapshot is None:
        message = (
            f"未找到前置股票池快照（{date_str or expected_trading_day()}），"
            f"跳过统一过滤，沿用脚本原有股票池"
        )
        if strict:
            raise FileNotFoundError(message)
        logger.warning(f"⚠️  [{label}] {message}")
        return list(tickers)
    return _universe_from_snapshot(tickers, snapshot, label=label, keep_hk=keep_hk)


def resolve_universe_file(date_str: str | None = None) -> Path:
    """返回本轮应消费的股票池快照路径。

    优先级：环境变量 ``TRADING_KRONO_UNIVERSE_FILE`` > 结果目录约定
    ``outputs/results/universe_YYYYMMDD.json``。
    """
    env_file = os.getenv(UNIVERSE_FILE_ENV)
    if env_file:
        return Path(env_file)
    return universe_path(date_str or expected_trading_day())


def load_universe_tickers(date_str: str | None = None) -> list[str] | None:
    """从快照文件读取当日股票池（带前缀 ticker 列表）；缺失或损坏返回 None。"""
    snapshot = _read_snapshot(resolve_universe_file(date_str))
    if snapshot is None:
        return None
    return [str(t) for t in snapshot.get("universe", [])]


def consume_universe(
    tickers: list[str],
    date_str: str | None = None,
    *,
    label: str = "",
    keep_hk: bool = True,
) -> list[str]:
    """以 L3 已产出的股票池快照为单一真源对 tickers 做交集过滤。

    ``universe`` step 在 L3 完成一次快照产出，下游选股脚本直接读取该快照，
    不再各自调用 :func:`apply_universe_filter`。快照缺失（单步/离线运行）
    时回退到 :func:`apply_universe_filter`，其内部再缺失时原样返回并发出
    警告，保持灰度兼容。

    Args:
        tickers: 待过滤的 ticker 列表（带前缀或 6 位裸代码均可）。
        date_str: 分析日期，缺省为最近交易日。
        label: 日志标签（脚本名）。
        keep_hk: 是否保留港股（港股无 A 股 ST/停牌口径，白名单分析仍需）。

    Returns:
        过滤后的 ticker 列表（保持原顺序）。
    """
    date_str = date_str or expected_trading_day()
    snapshot = _read_snapshot(resolve_universe_file(date_str))
    if snapshot is None:
        return apply_universe_filter(tickers, date_str, label=label, keep_hk=keep_hk)
    return _universe_from_snapshot(tickers, snapshot, label=label, keep_hk=keep_hk)
