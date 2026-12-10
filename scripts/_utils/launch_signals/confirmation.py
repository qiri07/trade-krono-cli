"""scripts._utils.launch_signals.confirmation — 确认质量评分（30 分，权重最高）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

from scripts.indicators import calc_ma

from .models import LaunchSignalParams


def check_confirmation_quality(
    close: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams,
    breakout_price: float,
    breakout_idx: int,
) -> tuple[float, list[str], dict[str, object]]:
    """检查确认质量（30 分，权重最高）。

    包括：突破后 3-5 日守住突破位、回踩缩量、量能中枢上移、均线多头排列。

    Parameters
    ----------
    close : pd.Series
        收盘价序列。
    volume : pd.Series
        成交量序列。
    params : LaunchSignalParams
        信号参数。
    breakout_price : float
        突破位价格。
    breakout_idx : int
        突破日在序列中的索引。

    Returns:
        (得分, 理由列表, 指标明细)。
    """
    score = 0.0
    reasons: list[str] = []
    metrics: dict[str, object] = {}

    n = len(close)
    if breakout_idx is None or breakout_idx >= n - 1:
        return 0.0, ["无有效突破日，跳过确认质量评估"], metrics

    # 1. 突破后 confirm_days 日收盘价均守住突破位
    confirm_ok = True
    confirm_count = 0
    for k in range(1, params.confirm_days + 1):
        if breakout_idx + k >= n:
            break
        if close.iloc[breakout_idx + k] >= breakout_price:
            confirm_count += 1
        else:
            confirm_ok = False
            break
    metrics["confirm_days_ok"] = confirm_count
    if confirm_ok and confirm_count >= params.confirm_days:
        score += params.weight_confirm * 0.4
        reasons.append(f"突破后 {confirm_count} 日均守住突破位")
    else:
        reasons.append(f"突破后仅 {confirm_count} 日守住突破位（需 ≥ {params.confirm_days} 日）")

    # 2. 回踩缩量：寻找突破后首个回踩日，量 ≤ 突破日量 * 0.5
    breakout_vol = float(volume.iloc[breakout_idx])
    pullback_found = False
    pullback_vol_ratio = 1.0
    for k in range(1, min(params.confirm_days + 3, n - breakout_idx - 1)):
        if close.iloc[breakout_idx + k] < breakout_price:
            pullback_found = True
            pullback_vol_ratio = float(volume.iloc[breakout_idx + k]) / breakout_vol if breakout_vol > 0 else 1.0
            break
    metrics["pullback_vol_ratio"] = pullback_vol_ratio if pullback_found else None
    if pullback_found and pullback_vol_ratio <= params.pullback_vol_ratio_max:
        score += params.weight_confirm * 0.3
        reasons.append(f"回踩缩量（回踩量/突破量 = {pullback_vol_ratio:.2f} ≤ {params.pullback_vol_ratio_max:.0%}）")
    elif pullback_found:
        reasons.append(f"回踩未缩量（{pullback_vol_ratio:.2f} > {params.pullback_vol_ratio_max:.0%}）")
    else:
        reasons.append("未出现明显回踩，暂不扣分")

    # 3. 量能中枢上移：突破后 5 日均量 ≥ 突破前 20 日均量 * 1.2
    post_vol = float(volume.iloc[breakout_idx + 1 : breakout_idx + 6].mean()) if n > breakout_idx + 5 else 0.0
    pre_vol = float(volume.iloc[max(0, breakout_idx - 20) : breakout_idx].mean()) if breakout_idx > 0 else 0.0
    if pre_vol > 0 and post_vol > 0:
        vol_shift = post_vol / pre_vol
        metrics["vol_center_shift"] = vol_shift
        if vol_shift >= params.vol_center_shift_min:
            score += params.weight_confirm * 0.2
            reasons.append(f"量能中枢上移（突破后 5 日均量 / 突破前 20 日均量 = {vol_shift:.2f} ≥ {params.vol_center_shift_min:.1f}）")
        else:
            reasons.append(f"量能中枢未上移（{vol_shift:.2f} < {params.vol_center_shift_min:.1f}）")
    else:
        metrics["vol_center_shift"] = None
        reasons.append("量能数据不足，跳过中枢上移评分")

    # 4. 均线多头排列（MA5>MA10>MA20>MA60）且 MA60 向上
    ma5 = calc_ma(close, 5)
    ma10 = calc_ma(close, 10)
    ma20 = calc_ma(close, 20)
    ma60 = calc_ma(close, 60)
    try:
        px = float(close.iloc[-1])
        m5 = float(ma5.iloc[-1])
        m10 = float(ma10.iloc[-1])
        m20 = float(ma20.iloc[-1])
        m60 = float(ma60.iloc[-1])
        m60_prev = float(ma60.iloc[-2])
        if px > m5 > m10 > m20 > m60 and m60 > m60_prev:
            score += params.weight_confirm * 0.1
            reasons.append("均线多头排列且 MA60 向上")
        else:
            reasons.append("均线未形成多头排列或 MA60 未向上")
    except (TypeError, ValueError):
        reasons.append("均线数据不足，跳过多头排列评分")

    return score, reasons, metrics
