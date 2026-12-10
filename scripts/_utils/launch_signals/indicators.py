"""scripts._utils.launch_signals.indicators — OBV / ATR 等基础指标计算。"""

from __future__ import annotations

import pandas as pd


def compute_obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """计算能量潮（OBV）序列。

    OBV_t = OBV_{t-1} + Volume_t（收涨），-Volume_t（收跌），不变（平收）。

    Parameters
    ----------
    close : pd.Series
        收盘价序列。
    volume : pd.Series
        成交量序列，与 close 等长且索引对齐。

    Returns:
        与输入等长的 OBV 序列，首值为 0。
    """
    direction = close.diff().apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
    return (direction * volume).cumsum()


def compute_atr(
    high: pd.Series, low: pd.Series, close: pd.Series, window: int = 20
) -> pd.Series:
    """计算平均真实波幅（ATR）。

    TR = max(H - L, |H - Ref(C, 1)|, |L - Ref(C, 1)|)
    ATR = MA(TR, window)

    Parameters
    ----------
    high : pd.Series
        最高价序列。
    low : pd.Series
        最低价序列。
    close : pd.Series
        收盘价序列。
    window : int
        ATR 移动平均窗口，默认 20。

    Returns:
        与输入等长的 ATR 序列。
    """
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(window).mean()


def _consecutive_true_count(mask: pd.Series) -> int:
    """计算布尔序列从末尾开始的连续 True 天数。"""
    count = 0
    for val in mask.iloc[::-1]:
        if bool(val):
            count += 1
        else:
            break
    return count
