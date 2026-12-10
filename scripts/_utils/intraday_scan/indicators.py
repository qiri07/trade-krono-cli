"""scripts/_utils/intraday_scan/indicators.py — 盘中扫描技术指标纯计算。

不涉及网络与数据库；MA 与 MACD DIF 委托 scripts.indicators，与日线筛选
脚本共用同一实现，保证口径一致。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from scripts.indicators import calc_ma, calc_macd_dif_series


def _coerce_floats(values: list[Any]) -> list[float]:
    """将序列安全转换为 float 列表（非数字项按 NaN 处理）。"""
    coerced: list[float] = []
    for v in values:
        try:
            coerced.append(float(v))
        except (TypeError, ValueError):
            coerced.append(float("nan"))
    return coerced


def _calc_ma(closes: list[float], window: int) -> list[float]:
    """简单移动平均，返回与 closes 等长的列表（前 window-1 个为 NaN）。"""
    closes = _coerce_floats(closes)
    if not closes:
        return []
    series = calc_ma(pd.Series(closes, dtype="float64"), window)
    return [float(value) for value in series.tolist()]


def _calc_macd_dif(closes: list[float], fast: int = 12, slow: int = 26) -> list[float]:
    """MACD DIF 线（EMA_fast - EMA_slow），与 closes 等长。"""
    closes = _coerce_floats(closes)
    if len(closes) < slow:
        return [float("nan")] * len(closes)
    series = pd.Series(closes, dtype="float64")
    dif_series = calc_macd_dif_series(series, fast, slow)
    return [float(value) for value in dif_series.tolist()]


def _check_golden_cross(closes: list[float], ref_idx: int = -2) -> bool:
    """MA5 刚上穿 MA13（已收盘 bar 处：前一根 MA5<=MA13，当前 MA5>MA13）。"""
    if len(closes) < 14:
        return False
    ma5 = _calc_ma(closes, 5)
    ma13 = _calc_ma(closes, 13)
    i = ref_idx
    if ma5[i] != ma5[i] or ma13[i] != ma13[i]:  # NaN 检查
        return False
    return ma5[i] > ma13[i] and ma5[i - 1] <= ma13[i - 1]


def _check_multi_head(closes: list[float], ref_idx: int = -2) -> bool:
    """多头排列：close > MA5 > MA10 > MA20（在已收盘 bar 处判断）。"""
    if len(closes) < 21:
        return False
    i = ref_idx
    ma5 = _calc_ma(closes, 5)
    ma10 = _calc_ma(closes, 10)
    ma20 = _calc_ma(closes, 20)
    px = closes[i]
    return px > ma5[i] > ma10[i] > ma20[i]


def _check_macd_rising(closes: list[float], ref_idx: int = -2) -> bool:
    """15min MACD DIF > 0 且 DIF 上升（已收盘 bar 处）。"""
    if len(closes) < 30:
        return False
    dif = _calc_macd_dif(closes)
    i = ref_idx
    return dif[i] > 0 and dif[i] > dif[i - 1]
