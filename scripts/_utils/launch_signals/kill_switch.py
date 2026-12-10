"""scripts._utils.launch_signals.kill_switch — Kill-Switch 证伪条件（一票否决）。"""

from __future__ import annotations

import pandas as pd

from scripts.indicators import calc_ma

from .models import LaunchSignalParams


def check_kill_switch(
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams,
    breakout_price: float,
    breakout_idx: int,
) -> list[str]:
    """检查 Kill-Switch 证伪条件（一票否决）。

    出现任一条件即判定信号失效。

    Parameters
    ----------
    close : pd.Series
        收盘价序列。
    high : pd.Series
        最高价序列。
    low : pd.Series
        最低价序列。
    volume : pd.Series
        成交量序列。
    params : LaunchSignalParams
        信号参数。
    breakout_price : float
        突破位价格。
    breakout_idx : int
        突破日在序列中的位置索引。

    Returns:
        被触发的证伪条件描述列表，空列表表示未触发任何 kill-switch。
    """
    triggered: list[str] = []

    n = len(close)
    # 突破后 3 日内跌回突破位（最可能的结局）
    lookback = min(params.confirm_days, n - breakout_idx - 1)
    for k in range(1, lookback + 1):
        if close.iloc[breakout_idx + k] < breakout_price:
            triggered.append("突破后 3 日内跌回突破位（Kill-Switch）")
            break

    # 回踩放量而非缩量（在 breakout_idx 之后寻找回踩日）
    vol_ma20 = calc_ma(volume, 20)
    # 找突破后首个低于突破阳线最低价的回踩日
    breakout_low = low.iloc[breakout_idx]
    pullback_idx: int | None = None
    for k in range(1, min(params.confirm_days + 3, n - breakout_idx - 1)):
        if low.iloc[breakout_idx + k] <= breakout_low:
            pullback_idx = breakout_idx + k
            break
    if pullback_idx is not None:
        if volume.iloc[pullback_idx] > volume.iloc[breakout_idx]:
            triggered.append("回踩放量而非缩量（出货而非洗盘，Kill-Switch）")

    # 量能次日即萎缩至均量线下（单日脉冲）
    if breakout_idx + 1 < n:
        v20 = vol_ma20.iloc[breakout_idx + 1]
        if not pd.isna(v20) and volume.iloc[breakout_idx + 1] < v20:
            triggered.append("突破次日量能萎缩至均量线下（单日脉冲，Kill-Switch）")

    # 换手率暴增而价格滞涨（>warn 且当日收阴，缺流通股本时以价量关系近似）
    turnover = volume.iloc[breakout_idx] / max(close.iloc[breakout_idx], 1e-9)
    if (
        turnover > params.turnover_warn
        and breakout_idx > 0
        and close.iloc[breakout_idx] <= close.iloc[breakout_idx - 1]
    ):
        triggered.append("换手率暴增而价格滞涨（Kill-Switch）")

    return triggered
