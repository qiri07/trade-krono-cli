"""scripts._utils.launch_signal_scan.scan — 启动信号单次扫描与总编排。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from loguru import logger

from scripts._utils import (
    filter_stock_universe,
    get_all_tickers,
    load_metadata_index,
)
from scripts._utils.launch_signal_scan.entry import _build_launch_signal_entry
from scripts._utils.launch_signal_scan.kline import _load_kline_from_cache
from scripts._utils.launch_signal_scan.params import _grid_param_sets, _tune_params
from scripts._utils.launch_signal_scan.push import _push_feishu
from scripts._utils.launch_signals import LaunchSignalParams
from scripts._utils.macd_ma_screener.names import _fetch_all_stock_names
from trade_krono_cli.config import get_settings


def _run_scan_once(
    date_str: str,
    universe: list[str],
    meta: dict[str, dict[str, object]],
    db_path: Path,
    params: LaunchSignalParams,
    min_score: float,
    name_map: dict[str, str] | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """单次扫描全部候选，返回 (all_results, signals)。

    每只票均用给定参数与 min_score 计算信号，结果按得分降序。
    """
    from scripts._utils.launch_signals import compute_launch_signal

    results: list[dict[str, object]] = []
    signals: list[dict[str, object]] = []

    for i, ticker in enumerate(universe, 1):
        df = _load_kline_from_cache(ticker, db_path)
        if df is None or len(df) < 100:
            continue
        try:
            result = compute_launch_signal(
                ticker=ticker,
                close=df["close"],
                high=df["high"],
                low=df["low"],
                volume=df["volume"],
                params=params,
                min_score=min_score,
            )
        except Exception as exc:  # noqa: BLE001 单只失败不应中断全量扫描
            logger.warning(f"⚠️ {ticker} 信号计算失败：{exc}")
            continue

        entry = _build_launch_signal_entry(ticker, result, meta, name_map)
        results.append(entry)
        if result.signal:
            signals.append(entry)

        if i % 100 == 0:
            logger.info(f"   已扫描 {i}/{len(universe)} 只，信号 {len(signals)} 只")

    results.sort(key=lambda e: float(cast("float", e.get("score", 0.0))), reverse=True)
    signals.sort(key=lambda e: float(cast("float", e.get("score", 0.0))), reverse=True)
    return results, signals


def run_scan(
    date_str: str,
    tickers: list[str] | None = None,
    min_score: float = 60.0,
    vr_min: float = 1.5,
    vr_max: float = 3.0,
    push: bool = False,
    per_stock_push: bool = False,
    per_stock_limit: int = 10,
    exclude_etf: bool = True,
    params: LaunchSignalParams | None = None,
    auto_tune: bool = False,
    max_tunes: int = 6,
    tune_mode: str = "none",
    tune_groups: int | None = None,
) -> dict[str, object]:
    """执行启动信号扫描。

    Parameters
    ----------
    date_str : str
        分析日期 YYYY-MM-DD。
    tickers : list[str] | None
        指定股票池（带前缀 ticker），None 时扫描全市场。
    min_score : float
        信号触发最低得分（默认 60）。
    vr_min : float
        VR 最小阈值。
    vr_max : float
        VR 最大阈值。
    push : bool
        是否飞书推送汇总卡片。
    per_stock_push : bool
        是否逐只推送飞书。
    per_stock_limit : int
        逐只推送上限（<=0 表示不限）。
    exclude_etf : bool
        是否剔除 ETF（默认 True，大行情启动信号主要针对 A 股）。
    params : LaunchSignalParams | None
        自定义参数，None 时使用 vr_min/vr_max 构造基准参数。
    auto_tune : bool
        是否启用自动调参（首轮无信号时放宽阈值重跑，直至出现信号或达上限）。
        等价于 tune_mode="auto"，保留用于向后兼容。
    max_tunes : int
        auto 模式下最大放宽轮数（默认 6）。
    tune_mode : str
        调参模式："none"（单轮，默认）、"auto"（首轮无信号则放宽）、“grid”（多组参数网格测试）。
    tune_groups : int | None
        grid 模式下测试的参数组数（None 表示全部预设组）。

    Returns:
        可落盘的结果 dict。
    """
    settings = get_settings()
    results_dir = Path(settings.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(settings.cache_dir) / "pipeline_cache.db"

    # ── 股票池 ──
    all_tickers = get_all_tickers() if tickers is None else list(tickers)

    # 前置过滤：排除北交所/港股/ST；ETF 由参数控制
    meta = load_metadata_index()
    universe = filter_stock_universe(
        all_tickers,
        metadata=meta,
        exclude_st=True,
        exclude_bse=True,
        exclude_hk=True,
        exclude_etf=exclude_etf,
    )
    logger.info(f"📊 启动信号扫描：候选股票池 {len(universe)} 只（日期={date_str}）")

    # ── 名称映射：优先从 stock_name_cache 获取（metadata 中 name 可能为空） ──
    name_map = _fetch_all_stock_names(date_str)
    if not name_map:
        logger.warning("⚠️ 名称映射为空，信号结果中可能不显示股票名称")

    # ── 基准参数 ──
    base_params = (
        params
        if params is not None
        else LaunchSignalParams(vr_min=vr_min, vr_max=vr_max)
    )

    # ── 统一调参模式 ──
    # auto_tune 保留向后兼容：True 时等价于 tune_mode="auto"
    effective_tune_mode = "auto" if auto_tune else tune_mode
    group_results: list[dict[str, object]] | None = None

    best_results: list[dict[str, object]] = []
    best_signals: list[dict[str, object]] = []
    best_params = base_params
    best_min_score = min_score
    best_iteration = 0

    if effective_tune_mode == "grid":
        # ── grid 模式：多组参数网格测试，每组跑一次全市场，汇总去重 ──
        param_groups = _grid_param_sets(base_params)
        if tune_groups is not None and tune_groups > 0:
            param_groups = param_groups[:tune_groups]
        group_results = []
        all_signal_entries: dict[str, dict[str, object]] = {}  # code6 -> 最高分 entry

        for gname, gparams, gmin_score in param_groups:
            results, signals = _run_scan_once(
                date_str, universe, meta, db_path, gparams, gmin_score, name_map
            )
            logger.info(
                f"   网格组 [{gname}]：扫描 {len(results)} 只，触发信号 {len(signals)} 只 "
                f"(min_score={gmin_score:.0f})"
            )
            group_results.append(
                {
                    "group": gname,
                    "min_score": gmin_score,
                    "scanned": len(results),
                    "signal_count": len(signals),
                    "params": {
                        "vr_min": gparams.vr_min,
                        "vr_max": gparams.vr_max,
                        "vol_dry_ratio": gparams.vol_dry_ratio,
                        "min_dry_days": gparams.min_dry_days,
                        "ma_squeeze_pct": gparams.ma_squeeze_pct,
                        "ma_squeeze_days": gparams.ma_squeeze_days,
                        "vol_squeeze_percentile": gparams.vol_squeeze_percentile,
                        "lookback_days": gparams.lookback_days,
                        "breakout_min_pct": gparams.breakout_min_pct,
                        "breakout_max_pct": gparams.breakout_max_pct,
                        "turnover_warn": gparams.turnover_warn,
                        "confirm_days": gparams.confirm_days,
                        "weight_buildup": gparams.weight_buildup,
                        "weight_ignition": gparams.weight_ignition,
                        "weight_confirm": gparams.weight_confirm,
                        "weight_env": gparams.weight_env,
                    },
                }
            )
            # 合并信号，按 ticker 去重，保留最高分
            for e in signals:
                code6 = str(e.get("code", ""))
                cur_score = float(cast("float", e.get("score", 0.0)))
                if code6 not in all_signal_entries or cur_score > float(
                    cast("float", all_signal_entries[code6].get("score", 0.0))
                ):
                    all_signal_entries[code6] = e

        signals = sorted(
            all_signal_entries.values(),
            key=lambda e: float(cast("float", e.get("score", 0.0))),
            reverse=True,
        )
        results = signals  # grid 模式下 all_results 即去重后的信号列表
        best_params = base_params
        best_min_score = min_score
        best_iteration = 0

    else:
        # ── none / auto 模式：单轮或首轮无信号时放宽重跑 ──
        iterations = range(max_tunes + 1) if effective_tune_mode == "auto" else [0]

        for iteration in iterations:
            cur_params = (
                base_params if iteration == 0 else _tune_params(base_params, iteration)
            )
            cur_min_score = (
                min_score if iteration == 0 else max(20.0, min_score - 10.0 * iteration)
            )
            results, signals = _run_scan_once(
                date_str, universe, meta, db_path, cur_params, cur_min_score, name_map
            )
            logger.info(
                f"   第 {iteration} 轮：扫描 {len(results)} 只，触发信号 {len(signals)} 只 "
                f"(min_score={cur_min_score:.0f})"
            )
            best_results, best_signals = results, signals
            best_params, best_min_score = cur_params, cur_min_score
            best_iteration = iteration
            if signals:
                break

        results, signals = best_results, best_signals

    # 按得分降序（_run_scan_once 已排序，此处保留显式排序以防万一）
    results.sort(key=lambda e: float(cast("float", e.get("score", 0.0))), reverse=True)
    signals.sort(key=lambda e: float(cast("float", e.get("score", 0.0))), reverse=True)

    dc = date_str.replace("-", "")
    out_file = results_dir / f"launch_signal_{dc}.json"
    payload: dict[str, object] = {
        "date": date_str,
        "total_scanned": len(results),
        "signal_count": len(signals),
        "min_score": best_min_score,
        "auto_tune": auto_tune,
        "tune_mode": effective_tune_mode,
        "tune_groups": tune_groups,
        "tune_iteration": best_iteration,
        "group_results": group_results,
        "params": {
            "vr_min": best_params.vr_min,
            "vr_max": best_params.vr_max,
            "vol_dry_ratio": best_params.vol_dry_ratio,
            "min_dry_days": best_params.min_dry_days,
            "ma_squeeze_pct": best_params.ma_squeeze_pct,
            "ma_squeeze_days": best_params.ma_squeeze_days,
            "vol_squeeze_percentile": best_params.vol_squeeze_percentile,
            "lookback_days": best_params.lookback_days,
            "breakout_min_pct": best_params.breakout_min_pct,
            "breakout_max_pct": best_params.breakout_max_pct,
            "turnover_warn": best_params.turnover_warn,
            "confirm_days": best_params.confirm_days,
            "weight_buildup": best_params.weight_buildup,
            "weight_ignition": best_params.weight_ignition,
            "weight_confirm": best_params.weight_confirm,
            "weight_env": best_params.weight_env,
        },
        "signals": signals,
        "all_results": results,
    }
    out_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(
        f"💾 启动信号结果已保存: {out_file} "
        f"（扫描 {len(results)} 只，触发信号 {len(signals)} 只，调参第 {best_iteration} 轮）"
    )

    # ── 飞书推送 ──
    if push:
        _push_feishu(
            date_str=date_str,
            signals=signals,
            total=len(results),
            per_stock_push=per_stock_push,
            per_stock_limit=per_stock_limit,
            group_results=group_results,
        )

    return payload
