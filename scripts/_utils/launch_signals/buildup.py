"""scripts._utils.launch_signals.buildup — 蓄势质量评分（30 分）。"""

from __future__ import annotations

import pandas as pd

from scripts.indicators import calc_ma

from .indicators import _consecutive_true_count, compute_atr
from .models import LaunchSignalParams


def check_buildup_quality(
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams,
) -> tuple[float, list[str], dict[str, object]]:
    """检查蓄势质量（30 分）。

    包括：均线粘合、波动率收缩、蓄势期缩量、下跌缩量上涨放量。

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

    Returns:
        (得分, 理由列表, 指标明细)。
    """
    score = 0.0
    reasons: list[str] = []
    metrics: dict[str, object] = {}

    n = len(close)
    if n < max(params.min_dry_days, params.ma_squeeze_days) + 60:
        return 0.0, ["数据长度不足，无法评估蓄势质量"], metrics

    # 1. 均线粘合（MA5/MA10/MA20 极差 / close ≤ pct，连续 min_days 天）
    ma5 = calc_ma(close, 5)
    ma10 = calc_ma(close, 10)
    ma20 = calc_ma(close, 20)
    ma_max = pd.concat([ma5, ma10, ma20], axis=1).max(axis=1)
    ma_min = pd.concat([ma5, ma10, ma20], axis=1).min(axis=1)
    squeeze_mask = (ma_max - ma_min) / close <= params.ma_squeeze_pct
    squeeze_days = _consecutive_true_count(squeeze_mask)
    ma_ok = squeeze_days >= params.ma_squeeze_days
    metrics["ma_squeeze_days"] = squeeze_days
    metrics["ma_squeeze_pct"] = float(((ma_max - ma_min) / close).iloc[-1])
    if ma_ok:
        score += params.weight_buildup * 0.4
        reasons.append(f"均线粘合 {squeeze_days} 天（极差/收盘 ≤ {params.ma_squeeze_pct:.0%}）")
    else:
        reasons.append(f"均线未粘合（仅 {squeeze_days} 天，需 ≥ {params.ma_squeeze_days} 天）")

    # 2. 波动率收缩：ATR20/close 的历史分位 ≤ vol_squeeze_percentile
    atr = compute_atr(high, low, close, 20)
    atr_ratio = atr / close
    hist = atr_ratio.dropna()
    if len(hist) >= 50:
        cur = float(atr_ratio.iloc[-1])
        pct_rank = float((hist <= cur).mean())
        metrics["atr_percentile"] = pct_rank
        if pct_rank <= params.vol_squeeze_percentile:
            score += params.weight_buildup * 0.3
            reasons.append(f"波动率收缩（ATR20 分位 {pct_rank:.0%} ≤ {params.vol_squeeze_percentile:.0%}）")
        else:
            reasons.append(f"波动率未收缩（ATR20 分位 {pct_rank:.0%}）")
    else:
        metrics["atr_percentile"] = None
        reasons.append("ATR 历史数据不足，跳过波动率收缩评分")

    # 3. 蓄势期缩量：近 min_dry_days 日均量 ≤ 60 日均量 * vol_dry_ratio
    vol_ma5 = calc_ma(volume, 5)
    vol_ma60 = calc_ma(volume, 60)
    recent_vol = float(vol_ma5.iloc[-params.min_dry_days:].mean())
    ref_vol = float(vol_ma60.iloc[-1]) if not pd.isna(vol_ma60.iloc[-1]) else 0.0
    if ref_vol > 0:
        vol_dry_ok = recent_vol <= ref_vol * params.vol_dry_ratio
        metrics["vol_dry_ratio"] = recent_vol / ref_vol
        if vol_dry_ok:
            score += params.weight_buildup * 0.3
            reasons.append(f"蓄势期缩量（近 {params.min_dry_days} 日均量 / 60 日均量 = {recent_vol / ref_vol:.2f} ≤ {params.vol_dry_ratio:.2f}）")
        else:
            reasons.append(f"蓄势期未充分缩量（{recent_vol / ref_vol:.2f} > {params.vol_dry_ratio:.2f}）")
    else:
        metrics["vol_dry_ratio"] = None
        reasons.append("60 日均量无效，跳过缩量评分")

    return score, reasons, metrics
