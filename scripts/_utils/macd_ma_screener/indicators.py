"""scripts._utils.macd_ma_screener.indicators — MACD 指标计算（向后兼容包装）。"""

from __future__ import annotations

import pandas as pd

from scripts.indicators import calc_macd_dif as _indicators_calc_macd_dif


def calc_macd_dif(closes: pd.Series, fast: int = 12, slow: int = 26) -> float | None:
    """MACD DIF 值（>0 表示 0 轴之上）。数据不足返回 None。

    下沉实现见 :func:`scripts.indicators.calc_macd_dif`；本函数为向后兼容包装，
    将数据不足时的 float("nan") 规范化为 None，保持与原签名一致。
    """
    val = _indicators_calc_macd_dif(closes, fast=fast, slow=slow)
    return None if pd.isna(val) else val
