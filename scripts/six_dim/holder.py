"""six_dim 选股 — 股东人数维度。

负责获取股东户数环比变化，并执行股东人数维度打分。

优先从 financial_cache 读取已持久化的 holders_* 字段（由 unified_data_pull
盘中/盘后模式写入），缓存缺失时回退到 akshare.stock_zh_a_gdhs 现场拉取。
"""

from __future__ import annotations

from datetime import date

import pandas as pd
from loguru import logger

from scripts._utils import expected_trading_day
from scripts.six_dim.constants import DIM_LABELS  # noqa: F401  (供兼容导入)
from trade_krono_cli.cache import get_cache  # noqa: E402


def _ticker_with_prefix(code: str) -> str:
    """将 6 位裸代码转为带交易所前缀的 ticker（sh./sz.）。"""
    if code.startswith("6"):
        return f"sh.{code}"
    return f"sz.{code}"


def _read_holders_from_cache(
    codes: list[str], date_str: str
) -> dict[str, dict[str, float]]:
    """从 financial_cache 读取股东户数字段。

    Args:
        codes: 6 位裸代码列表。
        date_str: 缓存日期（YYYY-MM-DD）。

    Returns:
        {code: {"chg_pct": float, "holders": float, "avg_value": float}},
        仅包含缓存命中的股票。
    """
    cache = get_cache()
    result: dict[str, dict[str, float]] = {}
    for code in codes:
        ticker = _ticker_with_prefix(code)
        data = cache.get_financial(ticker, date_str)
        if not data:
            continue
        holders_count = data.get("holders_count")
        change_pct = data.get("holders_change_pct")
        avg_value = data.get("holders_avg_value")
        if holders_count is None:
            continue
        try:
            result[code] = {
                "chg_pct": float(change_pct) if change_pct is not None else 0.0,
                "holders": float(holders_count),
                "avg_value": float(avg_value) if avg_value is not None else 0.0,
            }
        except (TypeError, ValueError):
            continue
    return result


def _fetch_holder_counts_akshare(
    today_date: date,
) -> dict[str, dict[str, float]]:
    """通过 akshare.stock_zh_a_gdhs 获取全市场股东户数（回退数据源）。

    尝试最近 6 个季度，取第一个有数据的季度。
    """
    for quarter in _recent_quarters(today_date, 6):
        try:
            import akshare as ak  # noqa: PLC0415

            df = ak.stock_zh_a_gdhs(symbol=quarter)
            if df is None or df.empty:
                continue
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning(f"股东户数 {quarter} 获取失败：{exc}")
            continue
        out: dict[str, dict[str, float]] = {}
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).zfill(6)
            chg = row.get("股东户数-增减比例")
            holders = row.get("股东户数-本次")
            avg_value = row.get("户均持股市值")
            try:
                out[code] = {
                    "chg_pct": float(chg) if chg is not None and not pd.isna(chg) else 0.0,
                    "holders": 0.0 if holders is None or pd.isna(holders) else float(holders),
                    "avg_value": 0.0 if avg_value is None or pd.isna(avg_value) else float(avg_value),
                }
            except (TypeError, ValueError):
                continue
        logger.info(f"股东户数（akshare回退）：{quarter} 期共 {len(out)} 只")
        return out
    logger.warning("股东户数：最近 6 个季度均未取到数据，该维度按中性 50 分处理")
    return {}


def _recent_quarters(today: date, n: int = 6) -> list[str]:
    """返回最近 n 个季度字符串（如 "20260331"），用于 akshare 查询。"""
    quarters: list[str] = []
    y, m = today.year, today.month
    for _ in range(n):
        q_month = ((m - 1) // 3) * 3
        if q_month == 0:
            q_month = 12
            y -= 1
        q_day = 31 if q_month in (3, 12) else 30
        quarters.append(f"{y}{q_month:02d}{q_day}")
        m = q_month - 2
        if m <= 0:
            m += 12
            y -= 1
    return quarters


def fetch_holder_counts(
    codes: list[str] | None = None,
    date_str: str | None = None,
    today: object | None = None,
) -> dict[str, dict[str, float]]:
    """获取股东户数数据。

    优先从 financial_cache 读取（由 unified_data_pull 持久化），缓存缺失时
    回退到 akshare.stock_zh_a_gdhs 现场拉取。

    Args:
        codes: 6 位裸代码列表；缺省 None 时尝试读取缓存中该日期的全部条目。
        date_str: 分析日期（YYYY-MM-DD），缺省使用最近交易日。
        today: 兼容旧签名，实际不使用。

    Returns:
        ``code -> {"chg_pct": 环比变化(%), "holders": 本次户数, "avg_value": 户均市值}``。
    """
    if date_str is None:
        date_str = expected_trading_day()

    # 优先从缓存读取
    if codes:
        cached = _read_holders_from_cache(codes, date_str)
        if cached:
            logger.info(f"股东户数：缓存命中 {len(cached)}/{len(codes)} 只")
            return cached

    # 缓存缺失或未指定 codes，回退到 akshare
    today_date = today if isinstance(today, date) else date.today()
    return _fetch_holder_counts_akshare(today_date)


def score_holder(info: dict[str, float] | None) -> tuple[float, str]:
    """股东人数打分：户数减少（筹码集中）加分，户数增加扣分。

    Args:
        info: :func:`fetch_holder_counts` 返回的字典。

    Returns:
        ``(0~100 分, 说明文本)``。
    """
    if info is None:
        return 50.0, "无股东户数"
    chg_pct = info.get("chg_pct", 0.0)
    if chg_pct < 0:
        score = min(100, 50 + abs(chg_pct) * 5)
        detail = f"股东户数减少 {abs(chg_pct):.1f}%，筹码明显集中"
    else:
        score = max(0, 50 - chg_pct * 5)
        detail = f"股东户数增加 {chg_pct:.1f}%"
    return round(score, 1), detail

__all__ = [
    "fetch_holder_counts",
    "score_holder",
]
