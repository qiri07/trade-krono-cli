"""trade_krono_cli.backtest_legacy — 基于 EvalRecord 的 A 股风格历史信号回测引擎。

这是 ``backtest_engine.py`（向量化回测引擎）之前的经典实现，保留用于
``PredictionEvaluator`` 的预测评估回测路径，接口与返回值沿用
``eval_data.BacktestResult``。

公共 API：
  - BacktestEngine：经典 EvalRecord 回测引擎（见 engine.py）
  - OrderType / Side / TradeLog / CloseLog：订单类型、交易方向、交易记录、平仓日志
  - MIN_TRADING_DAYS：最小交易日数量常量
  - _month_start / _next_trading_day / _week_start：交易日辅助（来自 backtest_prices）
"""

from __future__ import annotations

# 向后兼容重导出：价格辅助函数（来自 backtest_prices）
from trade_krono_cli.backtest_prices import (  # noqa: E402, F401
    _month_start,
    _next_trading_day,
    _week_start,
)

from .engine import BacktestEngine
from .models import (  # noqa: F401
    MIN_TRADING_DAYS,
    CloseLog,
    OrderType,
    Side,
    TradeLog,
    _Position,
)

__all__ = [
    "BacktestEngine",
    "CloseLog",
    "MIN_TRADING_DAYS",
    "OrderType",
    "Side",
    "TradeLog",
    "_Position",
    "_month_start",
    "_next_trading_day",
    "_week_start",
]
