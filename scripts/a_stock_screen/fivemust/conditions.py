"""scripts.a_stock_screen.fivemust.conditions — 五个筛选条件的独立判定。"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any  # 规则字段值类型混杂，Any 为合理

from .constants import FIVEMUST_RULES
from .kline import _load_share_cap

if TYPE_CHECKING:
    import pandas as pd


def _eval_cond1_history_low(
    df: pd.DataFrame | None, date_str: str, rules: dict[str, Any]
) -> tuple[bool, str, float | None]:
    """条件 1：历史低位。

    3 年收盘价分位数 = (当前收盘价 - 3 年最低价) / (3 年最高价 - 3 年最低价)。
    分位数 ≤ rules["price_percentile_max"] 时通过。
    """
    max_pct = float(rules["price_percentile_max"])
    lookback = int(rules["lookback_trading_days"])
    if df is None or df.empty or "close" not in df.columns:
        return False, "无 K 线数据", None
    closes = df["close"].astype(float)
    if len(closes) < 20:
        return False, "K 线数据不足（<20 根）", None
    window = closes.tail(lookback) if len(closes) > lookback else closes
    cur = float(closes.iloc[-1])
    lo = float(window.min())
    hi = float(window.max())
    if hi <= lo:
        return False, "3 年价格无波动", None
    pct = (cur - lo) / (hi - lo)
    ok = pct <= max_pct
    return (
        ok,
        "" if ok else f"3年价格分位 {pct:.0%} > {max_pct:.0%}",
        pct,
    )


def _eval_cond2_bottom_solid(
    df: pd.DataFrame | None, rules: dict[str, Any]
) -> tuple[bool, str, float | None, float | None]:
    """条件 2：底部扎实。

    - 近 20 日波动率 = (20 日最高 - 20 日最低) / 20 日最低 ≤ max_20d_volatility
    - 最近 5 日累计涨幅 ≤ max_5d_return
    """
    max_vol = float(rules["max_20d_volatility"])
    max_ret = float(rules["max_5d_return"])
    if (
        df is None
        or df.empty
        or "close" not in df.columns
        or "high" not in df.columns
        or "low" not in df.columns
    ):
        return False, "无 K 线数据", None, None
    closes = df["close"].astype(float)
    highs = df["high"].astype(float)
    lows = df["low"].astype(float)
    if len(closes) < 21:
        return False, "K 线数据不足（<21 根）", None, None
    high_20 = float(highs.tail(20).max())
    low_20 = float(lows.tail(20).min())
    vol = (high_20 - low_20) / low_20 if low_20 > 0 else 1.0
    cur = float(closes.iloc[-1])
    prev_5 = float(closes.iloc[-6])
    ret5 = (cur - prev_5) / prev_5 if prev_5 > 0 else 1.0
    reasons: list[str] = []
    if vol > max_vol:
        reasons.append(f"20日波动率 {vol:.0%} > {max_vol:.0%}")
    if ret5 > max_ret:
        reasons.append(f"5日涨幅 {ret5:.0%} > {max_ret:.0%}")
    ok = not reasons
    return (
        ok,
        "; ".join(reasons) if reasons else "",
        vol,
        ret5,
    )


def _eval_cond3_performance(
    fin_latest: dict[str, Any] | None,
    cfo: float | None,
) -> tuple[bool, str, float | None, float | None, float | None, float | None]:
    """条件 3：业绩优秀。

    ROE ≥ min_roe、扣非 ROE ≥ min_roe_excl、净利润 TTM > 0、经营现金流 > 0。
    """
    min_roe = float(FIVEMUST_RULES["min_roe"])
    min_roe_excl = float(FIVEMUST_RULES["min_roe_excl"])
    roe: float | None = None
    roe_excl: float | None = None
    net_profit_ttm: float | None = None
    reasons: list[str] = []

    if fin_latest is None:
        return False, "无财务数据", None, None, None, None
    roe = fin_latest.get("roe")
    roe_excl = fin_latest.get("roe_excl")
    if roe is not None and roe < min_roe:
        reasons.append(f"ROE {roe:.1f}% < {min_roe:.1f}%")
    if roe_excl is not None and roe_excl < min_roe_excl:
        reasons.append(f"扣非ROE {roe_excl:.1f}% < {min_roe_excl:.1f}%")
    if net_profit_ttm is not None and net_profit_ttm <= 0:
        reasons.append(f"净利润TTM {net_profit_ttm:,.0f} <= 0")
    if cfo is not None and cfo <= 0:
        reasons.append(f"经营现金流 {cfo:,.0f} <= 0")

    ok = not reasons
    return ok, "; ".join(reasons) if reasons else "", roe, roe_excl, net_profit_ttm, cfo


def _eval_cond4_concentration(
    turnover_rate_20d: float | None,
) -> tuple[bool, str, float | None]:
    """条件 4：筹码集中（基于本地 K 线换手率）。

    近 20 日日均换手率 < 阈值（默认 1.5%），说明筹码集中不轻易流出，
    疑似主力高控盘。数据全部来自本地 K 线 + share_cap_cache，不调用任何接口。
    """
    max_turnover = float(FIVEMUST_RULES["max_turnover_rate_20d"])
    if turnover_rate_20d is None:
        return False, "无换手率数据", None
    ok = turnover_rate_20d < max_turnover
    return (
        ok,
        "" if ok else f"20日日均换手率 {turnover_rate_20d:.2%} >= {max_turnover:.0%}",
        turnover_rate_20d,
    )


def _eval_cond4_concentration_from_holder(
    holder_change_pct: float | None,
) -> tuple[bool, str, float | None]:
    """条件 4：筹码集中（基于 akshare 股东户数环比，接口补漏）。

    股东户数环比减少（<0），说明筹码集中，疑似主力高控盘。
    数据来自 akshare 接口，仅用于本地无换手率数据时的补漏。

    Args:
        holder_change_pct: 股东户数环比变化率（负数表示减少）。

    Returns:
        (是否通过, 原因, 环比变化率)
    """
    if holder_change_pct is None:
        return False, "无股东户数数据", None
    ok = holder_change_pct < 0
    return (
        ok,
        "" if ok else f"股东户数环比 {holder_change_pct:.2%} 未减少",
        holder_change_pct,
    )


def _eval_cond5_breakout(
    df: pd.DataFrame | None, rules: dict[str, Any]
) -> tuple[bool, str, float | None, float | None, None, None, None]:
    """条件 5：日K多头排列且向上突破。

    MA5 > MA13，收盘价 > MA5。
    """
    m_fast = int(rules["ma_fast"])
    m_mid13 = int(rules["ma13"])
    if (
        df is None
        or df.empty
        or "close" not in df.columns
        or len(df) < m_mid13 + 5
    ):
        return False, "K 线数据不足", None, None, None, None, None
    close = df["close"].astype(float)
    cur = float(close.iloc[-1])
    ma5 = float(close.rolling(m_fast).mean().iloc[-1])
    ma13 = float(close.rolling(m_mid13).mean().iloc[-1])
    reasons: list[str] = []
    if not (ma5 > ma13):
        reasons.append(f"非多头排列 MA5={ma5:.2f} MA13={ma13:.2f}")
    if cur <= ma5:
        reasons.append(f"收盘 {cur:.2f} ≤ MA5 {ma5:.2f}")
    ok = not reasons
    return ok, "; ".join(reasons) if reasons else "", ma5, ma13, None, None, None


def _compute_turnover_and_cap(
    conn: sqlite3.Connection, bare: str, df: pd.DataFrame | None
) -> tuple[float | None, float | None, float | None]:
    """基于本地 K 线 + share_cap_cache 计算近20日日均换手率和总市值。

    - 换手率 = 近20日日均成交额（元） / 总市值（元）
    - 总市值（元）= 总股本（万股） × 10000 × 最新收盘价（元）
    - 总股本从 share_cap_cache 读取（万股）；若缺失则无法计算换手率。

    Returns
    -------
    (turnover_rate_20d, market_cap_yi, share_cap_wan)
    """
    share_cap_wan = _load_share_cap(conn, bare)
    if share_cap_wan is None or share_cap_wan <= 0:
        return None, None, None
    if df is None or df.empty or "close" not in df.columns or "amount" not in df.columns:
        return None, None, share_cap_wan
    closes = df["close"].astype(float)
    amounts = df["amount"].astype(float)
    if len(closes) < 20 or len(amounts) < 20:
        return None, None, share_cap_wan
    close = float(closes.iloc[-1])
    avg_amount_20d = float(amounts.tail(20).mean())  # 元
    # 总市值（元）= 总股本（股）× 收盘价
    # 注：share_cap_cache.total_share_wan 字段名虽含"wan"，但实际存储的是股数（如 600007 约 10 亿股）
    market_cap_yuan = share_cap_wan * close
    if market_cap_yuan <= 0:
        return None, None, share_cap_wan
    turnover_rate = avg_amount_20d / market_cap_yuan
    market_cap_yi = market_cap_yuan / 1e8
    return turnover_rate, market_cap_yi, share_cap_wan
