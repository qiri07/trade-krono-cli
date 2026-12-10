"""intraday_scan 盘中扫描常量与信号定义。

纯常量/元数据，不依赖外部网络，便于各子模块与测试复用。
"""

from __future__ import annotations

# 扫描用的 15min 主周期；金叉 / 多头 / MACD 均在该周期上判断
PRIMARY_PERIOD = "15"
# 拉取 bar 数量上限（akshare 接口单次可返回 ~1970 根，取尾部足够多根即可）
_FETCH_PERIODS = 400
# 三线共振盘中变体：5min / 15min / 60min 三周期
RESONANCE_PERIODS = ("5", "15", "60")

# 默认参考 K 线索引（盘中时段使用 -2，即最后一根未完成 K 线的前一根）
_REF_IDX = -2

# 交易时间范围（上海/深圳交易所交易时间）
_TRADING_START = "09:30"
_TRADING_END = "15:00"

# 信号类型
SIG_GOLDEN_CROSS = "golden_cross"  # MA5 上穿 MA13（触发型）
SIG_MULTI_HEAD = "multi_head"  # close > MA5 > MA10 > MA20（状态型）
SIG_MACD_RISING = "macd_rising"  # 15min MACD DIF > 0 且上升
SIG_RESONANCE = "resonance"  # 5min + 15min + 60min 三周期 DIF 同时 > 0

_SIGNAL_LABELS: dict[str, str] = {
    SIG_GOLDEN_CROSS: "🟡 MA5×MA13金叉",
    SIG_MULTI_HEAD: "🔴 多头排列",
    SIG_MACD_RISING: "🟢 MACD DIF↑",
    SIG_RESONANCE: "⭐ 三线共振",
}

_MODE_TO_SIGNALS: dict[str, list[str]] = {
    "all": [SIG_GOLDEN_CROSS, SIG_MULTI_HEAD, SIG_MACD_RISING, SIG_RESONANCE],
    "golden_cross": [SIG_GOLDEN_CROSS],
    "multi_head": [SIG_MULTI_HEAD],
    "macd": [SIG_MACD_RISING],
    "resonance": [SIG_RESONANCE],
}

__all__ = [
    "PRIMARY_PERIOD",
    "_FETCH_PERIODS",
    "RESONANCE_PERIODS",
    "_REF_IDX",
    "_TRADING_START",
    "_TRADING_END",
    "SIG_GOLDEN_CROSS",
    "SIG_MULTI_HEAD",
    "SIG_MACD_RISING",
    "SIG_RESONANCE",
    "_SIGNAL_LABELS",
    "_MODE_TO_SIGNALS",
]
