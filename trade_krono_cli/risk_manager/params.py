"""trade_krono_cli.risk_manager.params — 默认风控参数与信号类型参数表。"""

from __future__ import annotations

from .enums import SignalType

DEFAULT_RISK_PER_TRADE = 0.02          # 单笔风险上限 2% 总资金
DEFAULT_MAX_POSITION_PCT = 0.10        # 单只最大仓位 10%
DEFAULT_RISK_REWARD_RATIO = 2.5        # 目标盈亏比 1:2.5
DEFAULT_ATR_PERIOD = 14
DEFAULT_ATR_MULTIPLIER_SL = 2.0        # 止损 ATR 倍数
DEFAULT_ATR_MULTIPLIER_TP = 5.0        # 止盈 ATR 倍数
DEFAULT_TRAILING_ACTIVATION_PCT = 0.03 # 移动止盈激活阈值 3%
DEFAULT_TRAILING_CALLBACK_PCT = 0.015  # 移动止盈回撤 1.5%

# 信号类型对应的风控参数调整
SIGNAL_TYPE_PARAMS: dict[SignalType, dict[str, float]] = {
    SignalType.TREND_FOLLOWING: {
        "risk_per_trade": 0.02,
        "max_position": 0.10,
        "rr_ratio": 3.0,
        "atr_mult_sl": 2.0,
        "atr_mult_tp": 6.0,
    },
    SignalType.MEAN_REVERSION: {
        "risk_per_trade": 0.015,
        "max_position": 0.08,
        "rr_ratio": 2.0,
        "atr_mult_sl": 1.5,
        "atr_mult_tp": 3.0,
    },
    SignalType.BREAKOUT: {
        "risk_per_trade": 0.02,
        "max_position": 0.10,
        "rr_ratio": 2.5,
        "atr_mult_sl": 1.5,
        "atr_mult_tp": 4.0,
    },
    SignalType.VALUE_INVESTING: {
        "risk_per_trade": 0.025,
        "max_position": 0.12,
        "rr_ratio": 2.0,
        "atr_mult_sl": 3.0,
        "atr_mult_tp": 4.0,
    },
    SignalType.INTRADAY: {
        "risk_per_trade": 0.01,
        "max_position": 0.05,
        "rr_ratio": 1.5,
        "atr_mult_sl": 1.0,
        "atr_mult_tp": 2.0,
    },
}


__all__ = [
    "DEFAULT_ATR_MULTIPLIER_SL",
    "DEFAULT_ATR_MULTIPLIER_TP",
    "DEFAULT_ATR_PERIOD",
    "DEFAULT_MAX_POSITION_PCT",
    "DEFAULT_RISK_PER_TRADE",
    "DEFAULT_RISK_REWARD_RATIO",
    "DEFAULT_TRAILING_ACTIVATION_PCT",
    "DEFAULT_TRAILING_CALLBACK_PCT",
    "SIGNAL_TYPE_PARAMS",
]
