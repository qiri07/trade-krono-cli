"""scripts._utils.launch_signals.ignition — 点火强度评分（25 分）。"""

from __future__ import annotations

import pandas as pd

from scripts.indicators import calc_ma

from .models import LaunchSignalParams


def check_ignition_strength(
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams,
    breakout_idx: int | None = None,
) -> tuple[float, list[str], dict[str, object], float | None, int | None]:
    """检查点火强度（25 分）。

    包括：突破幅度、VR 倍数、换手率、K线形态。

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
    breakout_idx : int | None
        突破日在序列中的索引。None 时使用序列最后一行（兼容旧行为）。

    Returns:
        (得分, 理由列表, 指标明细, 突破价, 突破日索引)。若未突破，突破价/索引为 None。
    """
    score = 0.0
    reasons: list[str] = []
    metrics: dict[str, object] = {}

    n = len(close)
    if n < 65:
        return 0.0, ["数据长度不足（<65 日），无法评估点火强度"], metrics, None, None

    vol_ma20 = calc_ma(volume, 20)

    # 确定评估位置：若指定 breakout_idx 则在该日评估，否则用序列最后一行
    idx = breakout_idx if breakout_idx is not None else n - 1

    # 前 60 日最高收盘价（不含当日，在评估位置处）
    prev_high60 = close.shift(1).rolling(60).max()
    cur_close = float(close.iloc[idx])
    prev_high = float(prev_high60.iloc[idx])

    if pd.isna(prev_high) or prev_high <= 0:
        return 0.0, ["前 60 日最高价无效"], metrics, None, None

    breakout_pct = (cur_close - prev_high) / prev_high
    metrics["breakout_pct"] = breakout_pct
    metrics["prev_high60"] = prev_high

    # 突破判定：收盘价突破前 60 日最高 ≥ breakout_min_pct
    is_breakout = breakout_pct >= params.breakout_min_pct
    if not is_breakout:
        reasons.append(f"未突破前 60 日高点（突破幅度 {breakout_pct:.2%} < {params.breakout_min_pct:.0%}）")
        return score, reasons, metrics, None, None

    # 突破幅度在 [min, max] 区间内得高分，>max 扣分
    if breakout_pct <= params.breakout_max_pct:
        score += params.weight_ignition * 0.4
        reasons.append(f"突破幅度 {breakout_pct:.2%}（在 {params.breakout_min_pct:.0%}~{params.breakout_max_pct:.0%} 区间）")
    else:
        score += params.weight_ignition * 0.15
        reasons.append(f"突破幅度 {breakout_pct:.2%} 超过 {params.breakout_max_pct:.0%}，疑似情绪高潮，扣分")

    # K 线形态：当日收阳、上影线短
    # 这里用 close > 前日 close 判断收阳
    is_yang = cur_close > float(close.iloc[idx - 1])
    if is_yang:
        score += params.weight_ignition * 0.2
        reasons.append("当日收阳")
    else:
        reasons.append("当日收阴")

    # VR = V / MA(V, 20)
    cur_vol = float(volume.iloc[idx])
    v20 = float(vol_ma20.iloc[idx])
    vr = cur_vol / v20 if v20 > 0 else 0.0
    metrics["vr"] = vr
    if params.vr_min <= vr <= params.vr_max:
        score += params.weight_ignition * 0.25
        reasons.append(f"VR {vr:.2f}（在 {params.vr_min}~{params.vr_max} 有效区间）")
    elif vr > params.vr_max:
        score += params.weight_ignition * 0.1
        reasons.append(f"VR {vr:.2f} > {params.vr_max}，极端放量需警惕")
    else:
        reasons.append(f"VR {vr:.2f} < {params.vr_min}，放量不足")

    # 换手率（近似：成交量 / 收盘价，实际应除以流通股本，此处仅作相对参考）
    turnover_proxy = cur_vol / cur_close if cur_close > 0 else 0.0
    metrics["turnover_proxy"] = turnover_proxy
    if params.turnover_min <= turnover_proxy <= params.turnover_max:
        score += params.weight_ignition * 0.15
        reasons.append(f"换手率代理值 {turnover_proxy:.2%}（健康区间）")
    elif turnover_proxy > params.turnover_warn:
        reasons.append(f"换手率代理值 {turnover_proxy:.2%} > {params.turnover_warn:.0%}，警惕派发")
    else:
        reasons.append(f"换手率代理值 {turnover_proxy:.2%} < {params.turnover_min:.0%}，量能偏小")

    return score, reasons, metrics, cur_close, idx
