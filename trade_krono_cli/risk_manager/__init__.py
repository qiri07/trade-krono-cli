"""trade_krono_cli.risk_manager — 风险管理模块。

提供单只股票仓位计算、止损/止盈、组合级风控、持仓监控等功能。
支持根据市场状态、波动率、信号强度动态调整风控参数。
"""

from __future__ import annotations

from .assess_signal_risk import assess_signal_risk
from .atr import calculate_atr
from .enums import RiskLevel, SignalType
from .models import (
    PortfolioRiskReport,
    PositionSizingResult,
    RiskAlert,
    StopLossResult,
    TakeProfitResult,
)
from .params import (
    DEFAULT_ATR_MULTIPLIER_SL,
    DEFAULT_ATR_MULTIPLIER_TP,
    DEFAULT_ATR_PERIOD,
    DEFAULT_MAX_POSITION_PCT,
    DEFAULT_RISK_PER_TRADE,
    DEFAULT_RISK_REWARD_RATIO,
    DEFAULT_TRAILING_ACTIVATION_PCT,
    DEFAULT_TRAILING_CALLBACK_PCT,
    SIGNAL_TYPE_PARAMS,
)
from .portfolio_risk import check_portfolio_risk
from .position_sizing import calculate_position_size
from .stop_loss import calculate_stop_loss
from .take_profit import calculate_take_profit

__all__ = [
    # enums
    "RiskLevel",
    "SignalType",
    # models
    "PositionSizingResult",
    "StopLossResult",
    "TakeProfitResult",
    "RiskAlert",
    "PortfolioRiskReport",
    # params
    "DEFAULT_ATR_PERIOD",
    "DEFAULT_ATR_MULTIPLIER_SL",
    "DEFAULT_ATR_MULTIPLIER_TP",
    "DEFAULT_MAX_POSITION_PCT",
    "DEFAULT_RISK_PER_TRADE",
    "DEFAULT_RISK_REWARD_RATIO",
    "DEFAULT_TRAILING_ACTIVATION_PCT",
    "DEFAULT_TRAILING_CALLBACK_PCT",
    "SIGNAL_TYPE_PARAMS",
    # functions
    "calculate_atr",
    "calculate_position_size",
    "calculate_stop_loss",
    "calculate_take_profit",
    "check_portfolio_risk",
    "assess_signal_risk",
]
