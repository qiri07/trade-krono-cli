"""trade_krono_cli.ta_runner — TradingAgents-Astock 封装层（兼容 shim）。

`TradingAgentsRunner` 与 `StockAnalysisResult` 的核心实现已拆至 `.core` / `.models`，
本模块保留 `trade_krono_cli.ta_runner` 导入路径，所有公开名称重新导出，现有
`from trade_krono_cli.ta_runner import ...` 与 `patch("trade_krono_cli.ta_runner.xxx")`
不做任何改动即可继续工作。
"""

from __future__ import annotations

from trade_krono_cli.adapters import TradingAgentsAdapterImpl  # noqa: F401 — 测试 patch 该模块属性

from .core import (  # noqa: F401
    _REPORT_ALIAS,
    _REPORT_KEYS,
    _TRADINGAGENTS_IMPORTED,
    SUMMARY_TRUNCATE_LEN,
    TradingAgentsRunner,
    _ensure_tradingagents_import,
    clear_tradingagents_imported,
)
from .models import StockAnalysisResult  # noqa: F401

__all__ = [
    "TradingAgentsRunner",
    "StockAnalysisResult",
    "TradingAgentsAdapterImpl",
    "clear_tradingagents_imported",
    "_TRADINGAGENTS_IMPORTED",
    "_ensure_tradingagents_import",
    "SUMMARY_TRUNCATE_LEN",
    "_REPORT_KEYS",
    "_REPORT_ALIAS",
]
