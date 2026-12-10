"""trade_krono_cli.risk_manager.enums — 风控枚举类型。"""

from __future__ import annotations

from enum import Enum


class SignalType(str, Enum):
    """信号类型，影响风控参数。"""
    TREND_FOLLOWING = "trend_following"     # 趋势跟踪（双均线、MACD、三线共振）
    MEAN_REVERSION = "mean_reversion"       # 均值回归（超跌反弹、底部形态）
    BREAKOUT = "breakout"                    # 突破（缠论三买、缠论笔向上、启动信号）
    VALUE_INVESTING = "value_investing"     # 价值投资（巴菲特、六维选股）
    INTRADAY = "intraday"                    # 盘中短线


class RiskLevel(str, Enum):
    """风险等级。"""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


__all__ = [
    "RiskLevel",
    "SignalType",
]
