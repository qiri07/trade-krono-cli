"""trade_krono_cli.risk_manager.atr — ATR（平均真实波幅）计算。"""

from __future__ import annotations

import pandas as pd

from .params import DEFAULT_ATR_PERIOD


def calculate_atr(
    df: pd.DataFrame,
    period: int = DEFAULT_ATR_PERIOD,
) -> float:
    """计算 ATR (Average True Range)。

    Args:
        df: 包含 high, low, close 列的 DataFrame
        period: ATR 周期

    Returns:
        当前 ATR 值
    """
    if len(df) < period + 1:
        return 0.0

    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)

    prev_close = close.shift(1)

    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()

    true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = true_range.rolling(period).mean().iloc[-1]

    return float(atr) if not pd.isna(atr) else 0.0


__all__ = [
    "calculate_atr",
]
