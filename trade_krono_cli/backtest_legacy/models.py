"""trade_krono_cli.backtest_legacy.models — 回测引擎数据模型。

从 backtest_legacy.py 拆分，保留订单类型、交易方向、平仓日志、
持仓快照、交易记录等数据模型与常量。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# 最小交易日数量（至少需要 2 个日期才能计算收益）
MIN_TRADING_DAYS: int = 2


class OrderType(str, Enum):
    """订单类型。"""

    MARKET = "market"  # 市价单（立即成交）
    LIMIT = "limit"  # 限价单（可挂单等待）


class Side(str, Enum):
    """交易方向。"""

    BUY = "buy"
    SELL = "sell"


@dataclass
class CloseLog:
    """单次平仓操作的执行日志。"""

    blocked: bool = False
    blocked_reason: str = ""
    trade_log: dict | None = None
    net_proceeds: float = 0.0
    order_type: str = "market"  # market | limit
    side: str = "sell"  # buy | sell


@dataclass
class _Position:
    """单只股票的持仓快照。"""

    ticker: str
    entry_date: str
    entry_price: float
    shares: int  # 股数（A 股 100 股整数倍）
    direction: str  # "UP" | "DOWN"
    cost_bps: float = 0.0
    order_type: str = "market"  # market | limit
    is_maker: bool = False  # 是否为挂单（maker）


@dataclass
class TradeLog:
    """单笔交易记录。"""

    date: str
    ticker: str
    action: str  # BUY | SELL
    price: float
    shares: int
    cost_bps: float
    order_type: str = "market"
    side: str = "buy"
    pnl: float = 0.0


__all__ = [
    "MIN_TRADING_DAYS",
    "OrderType",
    "Side",
    "CloseLog",
    "_Position",
    "TradeLog",
]
