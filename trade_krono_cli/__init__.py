"""trade-krono-cli — A股投研 + Kronos预测一体化流水线."""

from __future__ import annotations

from .backtest_engine import (
    BacktestConfig,
    BacktestResult,
    DailyPortfolioSnapshot,
    TradeRecord,
    VectorizedBacktestEngine,
    WalkForwardOptimizer,
    run_parameter_optimization,
)
from .factor_clusters import (
    FactorCluster,
    build_resonance_result,
    filter_by_resonance,
    get_cluster_weights,
)
from .market_state import (
    MarketState,
    MarketStateResult,
    get_factor_weights_for_state,
    get_position_limit_for_state,
    get_stop_loss_multiplier_for_state,
    identify_market_state,
)
from .risk_manager import (
    PortfolioRiskReport,
    PositionSizingResult,
    RiskAlert,
    RiskLevel,
    SignalType,
    StopLossResult,
    TakeProfitResult,
    assess_signal_risk,
    calculate_atr,
    calculate_position_size,
    calculate_stop_loss,
    calculate_take_profit,
    check_portfolio_risk,
)

__version__ = "0.1.0"

__all__ = [
    # factor_clusters
    "FactorCluster",
    "build_resonance_result",
    "filter_by_resonance",
    "get_cluster_weights",
    # market_state
    "MarketState",
    "MarketStateResult",
    "identify_market_state",
    "get_factor_weights_for_state",
    "get_position_limit_for_state",
    "get_stop_loss_multiplier_for_state",
    # risk_manager
    "RiskLevel",
    "SignalType",
    "PositionSizingResult",
    "StopLossResult",
    "TakeProfitResult",
    "RiskAlert",
    "PortfolioRiskReport",
    "calculate_atr",
    "calculate_position_size",
    "calculate_stop_loss",
    "calculate_take_profit",
    "check_portfolio_risk",
    "assess_signal_risk",
    # backtest_engine
    "BacktestConfig",
    "TradeRecord",
    "DailyPortfolioSnapshot",
    "BacktestResult",
    "VectorizedBacktestEngine",
    "WalkForwardOptimizer",
    "run_parameter_optimization",
]
