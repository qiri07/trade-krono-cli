"""scripts._utils.launch_signals.orchestrator — 启动信号总编排。"""

from __future__ import annotations

import pandas as pd

from .buildup import check_buildup_quality
from .confirmation import check_confirmation_quality
from .environment import check_environment_logic
from .ignition import check_ignition_strength
from .kill_switch import check_kill_switch
from .models import LaunchSignalParams, LaunchSignalResult


def _find_recent_breakout(
    close: pd.Series, params: LaunchSignalParams
) -> tuple[float | None, int | None]:
    """在最近 lookback_days 日内寻找突破日：收盘价突破前 60 日高 ≥ breakout_min_pct。

    从最近交易日往前扫描，返回第一个（最近）满足突破条件的日子，用于后续
    的 Kill-Switch / 确认质量评估。若未发现突破，返回 (None, None)。

    Parameters
    ----------
    close : pd.Series
        收盘价序列（按时间升序，最新在最后）。
    params : LaunchSignalParams
        信号参数。

    Returns:
        (breakout_price, breakout_idx)，无突破时为 (None, None)。
    """
    n = len(close)
    if n < 65:
        return None, None
    prev_high60 = close.shift(1).rolling(60).max()
    start = max(60, n - params.lookback_days)
    for idx in range(n - 1, start - 1, -1):
        cur_close = float(close.iloc[idx])
        prev_high = float(prev_high60.iloc[idx])
        if pd.isna(prev_high) or prev_high <= 0:
            continue
        if cur_close >= prev_high * (1 + params.breakout_min_pct):
            return cur_close, idx
    return None, None


def compute_launch_signal(
    ticker: str,
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams | None = None,
    board_codes: set[str] | None = None,
    min_score: float = 60.0,
) -> LaunchSignalResult:
    """计算单只股票的大行情启动信号。

    融合五模型结论：蓄势质量 + 点火强度 + 确认质量 + 环境与逻辑，
    先通过 Kill-Switch 证伪，再按加权打分判定是否触发信号。

    突破日不再限定在序列最后一行，而是在最近 ``lookback_days`` 日内查找
   （见 :func:`_find_recent_breakout`），点火/确认/Kill-Switch 均以该
    ``breakout_idx`` 为基准评估，因而历史上的已确认启动也能被打分。

    Parameters
    ----------
    ticker : str
        带前缀 ticker，如 sh.600519。
    close : pd.Series
        收盘价序列（需按时间升序，最新在最后）。
    high : pd.Series
        最高价序列。
    low : pd.Series
        最低价序列。
    volume : pd.Series
        成交量序列。
    params : LaunchSignalParams | None
        信号参数，None 时使用默认值。
    board_codes : set[str] | None
        同板块已触发信号的 ticker 集合，用于板块共振评分。
    min_score : float
        信号触发的最低总分（默认 60.0），由调用方/自动调参覆盖。

    Returns:
        LaunchSignalResult：包含 signal、score、reasons、kill_switch、metrics。
    """
    if params is None:
        params = LaunchSignalParams()

    kill_switch: list[str] = []
    reasons: list[str] = []
    metrics: dict[str, object] = {}

    # ── Step 0: 在最近 lookback_days 日内寻找突破日 ──
    breakout_price, breakout_idx = _find_recent_breakout(close, params)
    metrics["breakout_price"] = breakout_price
    metrics["breakout_idx"] = breakout_idx

    if breakout_price is None or breakout_idx is None:
        # 无突破：只做蓄势+环境评分，信号一定不触发
        buildup_score, buildup_reasons, buildup_metrics = check_buildup_quality(
            close, high, low, volume, params
        )
        env_score, env_reasons, env_metrics = check_environment_logic(
            close, volume, params, board_codes
        )
        total_score = buildup_score + env_score
        reasons.extend(buildup_reasons)
        reasons.extend(env_reasons)
        reasons.append(
            f"最近 {params.lookback_days} 日内未突破前 60 日高点（≥ {params.breakout_min_pct:.0%}）"
        )
        metrics.update(buildup_metrics)
        metrics.update(env_metrics)
        return LaunchSignalResult(
            ticker=ticker,
            signal=False,
            score=round(total_score, 1),
            reasons=reasons,
            kill_switch=[],
            metrics=metrics,
        )

    # ── Step 0.5: Kill-Switch 证伪（一票否决，以突破日为基准）──
    kill_switch = check_kill_switch(
        close, high, low, volume, params, breakout_price, breakout_idx
    )
    metrics["kill_switch"] = kill_switch

    # ── Step 1: 蓄势质量（30 分）──
    buildup_score, buildup_reasons, buildup_metrics = check_buildup_quality(
        close, high, low, volume, params
    )
    total_score = buildup_score
    reasons.extend(buildup_reasons)
    metrics.update(buildup_metrics)

    # ── Step 2: 点火强度（25 分，在突破日评估）──
    ignition_score, ignition_reasons, ignition_metrics, _, _ = (
        check_ignition_strength(close, high, low, volume, params, breakout_idx)
    )
    total_score += ignition_score
    reasons.extend(ignition_reasons)
    metrics.update(ignition_metrics)

    # ── Step 3: 确认质量（30 分，在突破日后评估）──
    confirm_score, confirm_reasons, confirm_metrics = check_confirmation_quality(
        close, volume, params, breakout_price, breakout_idx
    )
    total_score += confirm_score
    reasons.extend(confirm_reasons)
    metrics.update(confirm_metrics)

    # ── Step 4: 环境与逻辑（15 分）──
    env_score, env_reasons, env_metrics = check_environment_logic(
        close, volume, params, board_codes
    )
    total_score += env_score
    reasons.extend(env_reasons)
    metrics.update(env_metrics)

    # 信号触发条件：无 kill-switch 且总分 ≥ min_score
    signal = (not kill_switch) and (total_score >= min_score)

    return LaunchSignalResult(
        ticker=ticker,
        signal=signal,
        score=round(total_score, 1),
        reasons=reasons,
        kill_switch=kill_switch,
        metrics=metrics,
    )
