from __future__ import annotations

from datetime import datetime

import pandas as pd

from scripts._utils.kline_share import get_kline_cached

from .constants import (
    _CST,
    LIMIT_DOWN_PCT,
    LIMIT_UP_PCT,
    MAX_STALE_CALENDAR_DAYS,
    SUSPENSION_MAX_DAYS_30D,
)


def _check_price_and_kline(
    ticker: str, date_str: str | None = None
) -> tuple[float | None, float | None, bool, bool, bool, bool]:
    """从 K 线缓存读取价格、涨跌幅、停牌、成交量为零等信息。

    返回 (close, pct_change, suspended, volume_zero, limit_up, limit_down)。

    - suspended: 近 30 个交易日成交量为 0 的天数 > 5，或最新 K 线滞后超 5 个自然日
    - volume_zero: 最新一根 K 线成交量为 0
    - limit_up: 最新涨幅 >= LIMIT_UP_PCT
    - limit_down: 最新跌幅 <= LIMIT_DOWN_PCT
    """
    df = get_kline_cached(ticker, date_str=date_str)
    if df is None or df.empty:
        return None, None, False, False, False, False

    if "close" not in df.columns or "volume" not in df.columns:
        return None, None, False, False, False, False

    close_series = df["close"].astype("float64")
    volume_series = df["volume"].astype("float64")

    close = float(close_series.iloc[-1])
    volume_zero = float(volume_series.iloc[-1]) == 0.0

    # 涨跌幅
    pct_change: float | None = None
    limit_up = False
    limit_down = False
    if len(close_series) >= 2:
        prev_close = float(close_series.iloc[-2])
        if prev_close > 0:
            pct_change = (close - prev_close) / prev_close * 100.0
            if pct_change >= LIMIT_UP_PCT:
                limit_up = True
            elif pct_change <= LIMIT_DOWN_PCT:
                limit_down = True

    # 停牌：近 30 个交易日成交量为 0 的天数
    suspension_days = int((volume_series.tail(30) == 0.0).sum())
    suspended = suspension_days > SUSPENSION_MAX_DAYS_30D

    # 最新 K 线滞后判定
    ts_col = (
        "timestamps"
        if "timestamps" in df.columns
        else ("date" if "date" in df.columns else None)
    )
    if ts_col is not None:
        latest_date = pd.Timestamp(df[ts_col].iloc[-1]).to_pydatetime()
        if latest_date.tzinfo is None:
            latest_date = latest_date.replace(tzinfo=_CST)
        now = datetime.now(_CST)
        if (now - latest_date).days > MAX_STALE_CALENDAR_DAYS:
            suspended = True

    return close, pct_change, suspended, volume_zero, limit_up, limit_down
