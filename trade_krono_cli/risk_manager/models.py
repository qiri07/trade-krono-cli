"""trade_krono_cli.risk_manager.models — 风控数据模型（dataclass）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .enums import RiskLevel


@dataclass
class PositionSizingResult:
    """仓位计算结果。"""
    position_pct: float          # 建议仓位占总资金比例 (0-1)
    position_value: float        # 建议仓位金额
    shares: int                  # 建议买入股数（按板块申报单位取整：主板 100 股倍数/科创板 200 股起）
    risk_per_share: float        # 每股风险金额
    stop_loss_price: float       # 止损价
    take_profit_price: float     # 止盈价
    atr: float                   # ATR 值
    risk_reward_ratio: float     # 盈亏比
    max_loss_pct: float          # 最大亏损占总资金比例
    confidence: float            # 0-1 置信度


@dataclass
class StopLossResult:
    """止损计算结果。"""
    stop_loss_price: float
    stop_loss_pct: float         # 止损幅度
    atr: float
    atr_multiplier: float
    trailing_activated: bool = False
    trailing_price: float | None = None


@dataclass
class TakeProfitResult:
    """止盈计算结果。"""
    take_profit_price: float
    take_profit_pct: float       # 止盈幅度
    risk_reward_ratio: float
    partial_levels: list[dict] = field(default_factory=list)  # 分批止盈档位


@dataclass
class RiskAlert:
    """风险预警。"""
    level: RiskLevel
    message: str
    ticker: str | None = None
    metric: str | None = None
    value: float | None = None
    threshold: float | None = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class PortfolioRiskReport:
    """组合风险报告。"""
    total_value: float
    total_positions: int
    alerts: list[RiskAlert]
    sector_exposure: dict[str, float]      # 行业敞口
    factor_exposure: dict[str, float]      # 因子敞口
    max_drawdown_pct: float
    var_95: float                          # 95% VaR
    correlation_risk: float                # 相关性风险
    liquidity_risk: float                  # 流动性风险
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


__all__ = [
    "PositionSizingResult",
    "StopLossResult",
    "TakeProfitResult",
    "RiskAlert",
    "PortfolioRiskReport",
]
