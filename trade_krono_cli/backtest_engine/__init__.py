"""trade_krono_cli.backtest_engine — 向量化回测引擎。

公共 API：
  - VectorizedBacktestEngine：核心回测类（见 engine.py）
  - BacktestEngine / OrderType / Side / TradeLog / CloseLog：经典 EvalRecord
    引擎（来自 backtest_legacy，向后兼容）
  - BacktestRecord：回测记录（来自 backtest_benchmarks）
  - BacktestResult：回测结果（来自 eval_data）
"""

from __future__ import annotations

# 向后兼容重导出：经典 EvalRecord 回测引擎及类型
from trade_krono_cli.backtest_benchmarks import BacktestRecord  # noqa: F401
from trade_krono_cli.backtest_legacy import (  # noqa: E402, F401
    BacktestEngine,
    CloseLog,
    OrderType,
    Side,
    TradeLog,
)
from trade_krono_cli.eval_data import BacktestResult  # noqa: F401

from .engine import VectorizedBacktestEngine

__all__ = [
    "VectorizedBacktestEngine",
    "BacktestEngine",
    "CloseLog",
    "OrderType",
    "Side",
    "TradeLog",
    "BacktestRecord",
    "BacktestResult",
]
