"""six_dim 选股 — 估值维度。

负责获取五年 PE/PB 分位，并执行估值维度的门槛 + 打分。

优先从 financial_cache 读取已持久化的 pe_percentile_5y / pb_percentile_5y
（由 unified_data_pull 盘后模式写入），缓存缺失时回退到
akshare.stock_zh_valuation_baidu 现场计算。
"""

from __future__ import annotations

import pandas as pd
from loguru import logger

from scripts._utils import expected_trading_day
from scripts.six_dim.constants import MAX_PB, MAX_PE, MAX_PE_PCT, MAX_PEG
from trade_krono_cli.cache import get_cache  # noqa: E402


def _ticker_with_prefix(code: str) -> str:
    """将 6 位裸代码转为带交易所前缀的 ticker（sh./sz.）。"""
    if code.startswith("6"):
        return f"sh.{code}"
    return f"sz.{code}"


def _read_valuation_from_cache(
    codes: list[str], date_str: str
) -> dict[str, dict[str, float]]:
    """从 financial_cache 读取 pe_percentile_5y / pb_percentile_5y。

    Args:
        codes: 6 位裸代码列表。
        date_str: 缓存日期（YYYY-MM-DD）。

    Returns:
        {code: {"pe_pct": float, "pb_pct": float}}，仅包含缓存命中且两字段
        均非空的股票。
    """
    cache = get_cache()
    result: dict[str, dict[str, float]] = {}
    for code in codes:
        ticker = _ticker_with_prefix(code)
        data = cache.get_financial(ticker, date_str)
        if not data:
            continue
        pe_pct = data.get("pe_percentile_5y")
        pb_pct = data.get("pb_percentile_5y")
        if pe_pct is None or pb_pct is None:
            continue
        try:
            result[code] = {
                "pe_pct": float(pe_pct),
                "pb_pct": float(pb_pct),
            }
        except (TypeError, ValueError):
            continue
    return result


def _fetch_valuation_history_baidu(
    codes: list[str],
) -> dict[str, dict[str, float]]:
    """通过 akshare.stock_zh_valuation_baidu 获取每只股票近五年估值序列，
    计算 PE/PB 五年分位（百分位排名，0~100）。

    作为 financial_cache 的回退数据源。
    """
    import akshare as ak  # noqa: PLC0415

    result: dict[str, dict[str, float]] = {}
    for code in codes:
        try:
            df = ak.stock_zh_valuation_baidu(code=code)
            if df is None or df.empty:
                continue
            pe_col: str | None = None
            pb_col: str | None = None
            for col in df.columns:
                c = str(col).upper().strip()
                if c == "PE":
                    pe_col = str(col)
                elif c == "PB":
                    pb_col = str(col)
            if pe_col is None or pb_col is None:
                continue
            pe_series = pd.to_numeric(df[pe_col], errors="coerce").dropna()
            pb_series = pd.to_numeric(df[pb_col], errors="coerce").dropna()
            if pe_series.empty or pb_series.empty:
                continue
            pe_latest = float(pe_series.iloc[-1])
            pb_latest = float(pb_series.iloc[-1])
            pe_pct = float((pe_series <= pe_latest).mean() * 100)
            pb_pct = float((pb_series <= pb_latest).mean() * 100)
            result[code] = {
                "pe_pct": round(pe_pct, 1),
                "pb_pct": round(pb_pct, 1),
            }
            logger.info(f"估值 {code}: PE分位={pe_pct:.0f}% PB分位={pb_pct:.0f}%")
        except Exception as exc:  # noqa: BLE001 - akshare 网络异常不可控
            logger.warning(f"估值 {code} 获取失败：{exc}")
            continue
    return result


def fetch_valuation_history(
    codes: list[str], date_str: str | None = None
) -> dict[str, dict[str, float]]:
    """获取五年 PE/PB 分位。

    优先从 financial_cache 读取（由 unified_data_pull 盘后模式持久化），
    缓存缺失时回退到 akshare.stock_zh_valuation_baidu 现场计算。

    Args:
        codes: 股票代码列表（6 位裸代码）。
        date_str: 分析日期（YYYY-MM-DD），缺省使用最近交易日。

    Returns:
        代码 → 估值字典的映射，包含 ``pe_pct`` / ``pb_pct`` 字段。
    """
    if not codes:
        return {}

    if date_str is None:
        date_str = expected_trading_day()

    # 优先从缓存读取
    cached = _read_valuation_from_cache(codes, date_str)
    missing = [c for c in codes if c not in cached]

    if missing:
        logger.info(
            f"估值分位：缓存命中 {len(cached)}/{len(codes)} 只，"
            f"需回退 baidu {len(missing)} 只"
        )
        baidu_result = _fetch_valuation_history_baidu(missing)
        cached.update(baidu_result)

    logger.info(f"估值分位获取完成：{len(cached)}/{len(codes)} 只")
    return cached


def score_valuation(
    pe: float | None,
    pb: float | None,
    hist: dict[str, float] | None,
    profit_cagr: float,
) -> tuple[bool, float, str]:
    """估值维度门槛 + 打分。

    Args:
        pe: PE_TTM。
        pb: PB。
        hist: 五年估值历史（含 pe_pct, pb_pct, peg 等字段）。
        profit_cagr: 净利润 CAGR（%），用于计算 PEG。

    Returns:
        ``(是否通过, 0~100 分, 淘汰原因或通过说明)``。
    """
    if pe is None or not (0 < pe < MAX_PE):
        return False, 0.0, f"PE={pe} 不在 (0, {MAX_PE})"
    if pb is None or not (0 < pb < MAX_PB):
        return False, 0.0, f"PB={pb} 不在 (0, {MAX_PB})"

    pe_pct = hist.get("pe_pct") if hist else None
    pb_pct = hist.get("pb_pct") if hist else None
    peg = hist.get("peg") if hist else None
    if peg is None and profit_cagr > 0:
        peg = pe / profit_cagr

    if pe_pct is not None and pe_pct > MAX_PE_PCT:
        return False, 0.0, f"PE 五年分位 {pe_pct:.0f}% > {MAX_PE_PCT:.0f}%"
    if peg is not None and peg > MAX_PEG:
        return False, 0.0, f"PEG={peg:.2f} > {MAX_PEG}"

    # 打分：PE 分位占 40%、PB 分位占 30%、PEG 占 30%
    pe_score = (100 - (pe_pct or 50)) / 100 * 40 if pe_pct is not None else 20
    pb_score = (100 - (pb_pct or 50)) / 100 * 30 if pb_pct is not None else 15
    peg_score = max(0, (MAX_PEG - (peg or MAX_PEG)) / MAX_PEG * 30) if peg is not None else 15
    score = pe_score + pb_score + peg_score
    detail = f"PE={pe:.1f} PB={pb:.2f}"
    if pe_pct is not None:
        detail += f" PE分位{pe_pct:.0f}%"
    if peg is not None:
        detail += f" PEG={peg:.2f}"
    return True, round(score, 1), detail

__all__ = [
    "fetch_valuation_history",
    "score_valuation",
]
