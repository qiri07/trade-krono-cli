"""scripts._utils.hk_screen.data_fetcher.indicators — 港股技术/流动性指标计算。

职责：从 K 线 DataFrame 计算技术/流动性指标（严格按时间窗口）。
"""

from __future__ import annotations

from typing import Any  # 指标值类型混杂（float/int/None），Any 为合理

import pandas as pd

from .models import TRADING_DAYS_PER_YEAR


def compute_technical_indicators(
    df: pd.DataFrame, end_date: str | None = None
) -> dict[str, Any]:  # 指标值类型混杂（float/int/None）
    """从 K 线计算技术/流动性指标（严格按时间窗口）。

    计算项：
    - 最新价格（``end_date`` 当日或之前最后一个收盘价）
    - 近 20 个交易日日均成交额（港元）
    - 近 12 个月（252 交易日）最大回撤
    - 从历史高点跌幅（全历史，规则本身要求全历史高点）
    - 近 1 年（252 交易日）单日最大涨幅
    - 近 12 个月年化波动率（日收益标准差 × √252）
    - 近 30 个交易日停牌天数（成交量为 0）

    Args:
        df: K 线数据，需含 ``timestamps`` / ``close``，可选 ``volume`` / ``amount``。
        end_date: 分析日期 ``YYYY-MM-DD``；``None`` 使用数据最后一条。

    Returns:
        指标字典；数据不足返回空字典。
    """
    if df is None or df.empty or len(df) < 2:
        return {}

    work = df.copy()
    work["timestamps"] = pd.to_datetime(work["timestamps"])
    if end_date is not None:
        work = work.loc[work["timestamps"] <= pd.Timestamp(end_date)]
    if work.empty or len(work) < 2:
        return {}

    closes = work["close"].astype(float)
    volumes = (
        work["volume"].astype(float) if "volume" in work.columns else pd.Series(dtype=float)
    )
    amounts = (
        work["amount"].astype(float)
        if "amount" in work.columns
        else closes * volumes if len(volumes) == len(closes) else pd.Series(dtype=float)
    )

    latest_price = float(closes.iloc[-1])
    avg_turnover_20d = float(amounts.tail(20).mean()) if len(amounts) > 0 else None

    win = closes.tail(TRADING_DAYS_PER_YEAR)

    max_drawdown_12m = None
    if len(win) >= 2:
        rolling_max = win.cummax()
        drawdown = (win - rolling_max) / rolling_max
        max_drawdown_12m = float(abs(drawdown.min()))

    all_time_max = float(closes.max())
    drawdown_from_high = (
        float((all_time_max - latest_price) / all_time_max) if all_time_max > 0 else None
    )

    single_day_spike_1y = None
    annualized_volatility_12m = None
    if len(win) >= 3:
        rets = win.pct_change().dropna()
        if len(rets) > 0:
            single_day_spike_1y = float(rets.max())
        if len(rets) >= 2:
            annualized_volatility_12m = float(rets.std() * (TRADING_DAYS_PER_YEAR**0.5))

    suspension_days = int((volumes.tail(30) <= 0).sum()) if len(volumes) > 0 else None
    avg_amount_12m = float(amounts.tail(TRADING_DAYS_PER_YEAR).mean()) if len(amounts) > 0 else None

    return {
        "price": latest_price,
        "turnover_20d_avg": avg_turnover_20d,
        "avg_amount_12m": avg_amount_12m,
        "max_drawdown_12m": max_drawdown_12m,
        "drawdown_from_high": drawdown_from_high,
        "single_day_spike_1y": single_day_spike_1y,
        "annualized_volatility_12m": annualized_volatility_12m,
        "suspension_days_30d": suspension_days,
    }


def listing_days_from(df: pd.DataFrame | None, end_date: str) -> int | None:
    """根据 K 线首日推算上市自然日数（无数据返回 None）。"""
    if df is None or df.empty:
        return None
    first = pd.to_datetime(df["timestamps"].iloc[0])
    try:
        return int((pd.Timestamp(end_date) - first).days)
    except (ValueError, TypeError):
        return None


def safe_float(val: Any) -> float | None:  # 输入为 DataFrame 单元格，类型混杂
    """安全转换为 float；失败或 NaN 返回 None。"""
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if pd.isna(f):
        return None
    return f
