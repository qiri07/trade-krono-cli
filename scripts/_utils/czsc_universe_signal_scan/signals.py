"""scripts._utils.czsc_universe_signal_scan.signals — 信号计算与筛选。"""

from __future__ import annotations

import json
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import pandas as pd

from scripts._utils import (
    CACHE_DB,
    get_sqlite_conn,
    is_bse_or_hk,
    is_convertible_bond_ticker,
    is_etf_ticker,
    is_index_ticker,
    is_st_name,
)
from scripts.stock_name_cache import (
    batch_get_cached_stock_names,
    ensure_stock_name_table,
    resolve_stock_names,
)

from .constants import (
    BARS_DIR,
    CONDITION,
    INIT_N,
    MIN_BARS,
    OUT_DIR,
    SIGNALS_CONFIG,
    WORKERS,
)


def signal_key(full: str) -> str:
    return "_".join(full.split("_")[:3])


def screen_one(
    job: tuple[str, str | None, list[dict], dict],
) -> dict:
    """单只股票信号计算 worker（多进程使用，延迟导入 czsc 避免重复开销）。

    Parameters
    ----------
    job : tuple[str, str | None, list[dict], dict]
        (parquet 文件路径, asof 日期, 信号配置, 条件配置)

    Returns
    -------
    dict
        {"symbol", "matched", "dt", "close", "signals", "matched_signals"}
    """
    path, asof, cfg, cond = job
    try:
        df = pd.read_parquet(path)
        df["dt"] = pd.to_datetime(df["dt"])
        df = df.sort_values("dt", kind="stable").drop_duplicates("dt", keep="last").reset_index(drop=True)
        # czsc 信号（笔/均线/三买）仅基于最近 ~250 根日线，更早历史不影响判断，
        # 截断窗口可减少全市场扫描的内存与计算开销。
        keep = INIT_N + 50
        if len(df) > keep:
            df = df.tail(keep).reset_index(drop=True)
        if len(df) < MIN_BARS:
            return {
                "symbol": Path(path).stem,
                "matched": False,
                "dt": None,
                "close": None,
                "signals": {},
            }

        # 延迟导入，避免多进程重复导入 czsc 的开销
        from czsc import Event, Freq, format_standard_kline, generate_czsc_signals

        bars = format_standard_kline(df, freq=Freq("日线"))
        out = generate_czsc_signals(
            bars,
            signals_config=cfg,
            df=True,
            init_n=min(INIT_N, max(10, len(bars) - 1)),
        )
        out["dt"] = pd.to_datetime(out["dt"], utc=True).dt.tz_localize(None)
        if asof:
            out = out[out["dt"] <= pd.Timestamp(asof)]
        if out.empty:
            return {
                "symbol": Path(path).stem,
                "matched": False,
                "dt": None,
                "close": None,
                "signals": {},
            }

        row = out.iloc[-1]
        cols = [c for c in out.columns if len(str(c).split("_")) == 3]
        all_signals = {c: row[c] for c in cols}
        event = Event.load(cond)
        matched = bool(event.is_match(all_signals))
        keys = {signal_key(s) for s in event.unique_signals}
        dt_val = row["dt"]
        close_val = row["close"]
        return {
            "symbol": Path(path).stem,
            "matched": matched,
            "dt": str(dt_val.date()) if pd.notna(dt_val) else "",
            "close": float(close_val) if pd.notna(close_val) else 0.0,
            "signals": {k: v for k, v in all_signals.items() if k in keys},
            "matched_signals": event.unique_signals if matched else [],
        }
    except Exception as e:  # 单只股票异常不应中断全市场扫描
        from loguru import logger

        logger.warning(f"⚠️  跳过 {Path(path).stem}: {e}")
        return {
            "symbol": Path(path).stem,
            "matched": False,
            "dt": None,
            "close": None,
            "signals": {},
        }


def _exclude_st_tickers(tickers: list[str]) -> list[str]:
    """用本地名称缓存批量剔除 ST/退市标的（统一过滤逻辑）。

    名称未缓存（未知）的 ticker 保守保留，避免误杀；仅当名称明确命中
    ST/*ST/退市 关键词时剔除。名称缓存表不存在时自动建空表（幂等），
    因此本函数绝不会因缺表而中断全市场扫描。

    Args:
        tickers: 带交易所前缀的 ticker 列表。

    Returns:
        剔除 ST 后的 ticker 列表。
    """
    if not tickers:
        return tickers
    conn = get_sqlite_conn(CACHE_DB)
    try:
        ensure_stock_name_table(conn)
        name_map = batch_get_cached_stock_names(conn, tickers)
    finally:
        conn.close()
    kept = [t for t in tickers if not is_st_name(name_map.get(t, ""))]
    dropped = len(tickers) - len(kept)
    if dropped:
        from loguru import logger

        logger.info(f"🧹 缠论扫描剔除 ST/退市 {dropped} 只")
    return kept


def _filter_paths(paths: list[Path]) -> list[Path]:
    """过滤掉北交所/港股/ETF/指数/转债，仅保留 A 股（沪深），并剔除 ST/退市。"""
    paths = [
        p for p in paths
        if not is_bse_or_hk(p.stem)
        and not is_etf_ticker(p.stem)
        and not is_index_ticker(p.stem)
        and not is_convertible_bond_ticker(p.stem)
    ]
    paths = [p for p in paths if p.stem in set(_exclude_st_tickers([p.stem for p in paths]))]
    return paths


def run_screen(
    asof: str | None,
    cfg: list[dict[str, object]],
    cond: dict[str, object],
    preset_name: str,
) -> dict:
    """跑一遍全市场筛选。

    Parameters
    ----------
    asof : str | None
        截面日期 YYYY-MM-DD，None 时回退当天。
    cfg : list[dict[str, object]]
        信号配置。
    cond : dict[str, object]
        条件配置（Event.load 用）。
    preset_name : str
        预设名称，用于输出 CSV 文件名。

    Returns
    -------
    dict
        筛选结果统计。
    """
    paths = sorted(BARS_DIR.glob("*.parquet"))
    paths = _filter_paths(paths)
    if not paths:
        return {"hits": 0, "total": 0, "hit_symbols": [], "seconds": 0.0}

    t0 = time.perf_counter()
    jobs = [(str(p), asof, cfg, cond) for p in paths]
    with ProcessPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(screen_one, jobs, chunksize=4))
    elapsed = time.perf_counter() - t0

    hits = [r for r in results if r["matched"]]
    asof_dc = (asof or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
    out_csv = OUT_DIR / f"matched_{preset_name}_{asof_dc}.csv"

    # 批量解析命中股票的名称（复用 stock_name_cache.resolve_stock_names）
    hit_symbols = [r["symbol"] for r in hits]
    _conn = get_sqlite_conn(CACHE_DB)
    try:
        name_map = resolve_stock_names(_conn, hit_symbols)
    finally:
        _conn.close()

    pd.DataFrame(
        [
            {
                "symbol": r["symbol"],
                "name": name_map.get(r["symbol"], ""),
                "dt": r["dt"],
                "close": r["close"],
                "signals": json.dumps(r["signals"], ensure_ascii=False),
                "matched_signals": json.dumps(r["matched_signals"], ensure_ascii=False),
            }
            for r in hits
        ],
        columns=["symbol", "name", "dt", "close", "signals", "matched_signals"],
    ).to_csv(out_csv, index=False, encoding="utf-8-sig")

    return {
        "preset": cond["name"],
        "asof": asof,
        "universe": len(results),
        "hits": len(hits),
        "hit_symbols": [r["symbol"] for r in hits],
        "seconds": round(elapsed, 2),
        "workers": WORKERS,
        "output_csv": str(out_csv),
    }


def daily_coverage(asof: str) -> dict:
    """统计当日 active 标的数 & 命中率。"""
    # 延迟导入 czsc，避免非多进程场景重复开销
    from czsc import Event, Freq, format_standard_kline, generate_czsc_signals

    paths = sorted(BARS_DIR.glob("*.parquet"))
    paths = _filter_paths(paths)
    ev = Event.load(CONDITION)
    hits_count = 0
    active_count = 0
    for p in paths:
        df = pd.read_parquet(p, columns=["dt"])
        dmax = df["dt"].max()
        if dmax is None or not pd.notna(dmax):
            continue
        dmax_str = str(dmax.date())
        if dmax_str == asof:
            active_count += 1
            # 只在 active 时算信号（省成本）
            full = pd.read_parquet(p)
            full["dt"] = pd.to_datetime(full["dt"])
            full = (
                full[full["dt"].notna()]
                .sort_values("dt", kind="stable")
                .drop_duplicates("dt", keep="last")
                .reset_index(drop=True)
            )
            if len(full) < MIN_BARS:
                continue
            bars = format_standard_kline(full, freq=Freq("日线"))
            out = generate_czsc_signals(
                bars, signals_config=SIGNALS_CONFIG, df=True, init_n=INIT_N
            )
            out["dt"] = pd.to_datetime(out["dt"], utc=True).dt.tz_localize(None)
            row = out[out["dt"] <= pd.Timestamp(asof)].tail(1)
            if row.empty:
                continue
            cols = [c for c in out.columns if len(str(c).split("_")) == 3]
            try:
                if ev.is_match({c: row.iloc[0][c] for c in cols}):
                    hits_count += 1
            except Exception:
                continue

    return {
        "date": asof,
        "active_symbols": active_count,
        "hits": hits_count,
        "hit_rate": round(hits_count / active_count, 4) if active_count else None,
    }
