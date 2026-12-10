"""scripts._utils.hk_screen.screener.models — 数据模型。

港股筛选结果与规则判定结果的数据类定义。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class HKScreenResult:
    """单只港股筛选结果（``None`` 表示数据未知）。"""

    ticker: str
    name: str = ""
    sector: str = ""
    industry: str = ""

    # 基础信息
    market_cap: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    dividend_yield: float | None = None

    # 流动性指标
    turnover_20d_avg: float | None = None
    turnover_rate_12m_avg: float | None = None

    # 上市信息
    listing_days: int | None = None
    is_hk_connect: bool | None = None
    is_hkd: bool | None = None
    is_common_stock: bool | None = None
    suspension_days_30d: int | None = None
    has_risk_warning: bool | None = None

    # 财务指标
    debt_to_asset: float | None = None
    non_gaap_profit_2y: bool | None = None
    clean_audit_2y: bool | None = None
    operating_cashflow_3y: bool | None = None
    revenue_growth_3y: bool | None = None
    gross_margin: float | None = None
    avg_roe_3y: float | None = None

    # 异常标的指标
    top_shareholder_pct: float | None = None
    max_drawdown_12m: float | None = None
    rights_issues_12m: int | None = None
    price: float | None = None
    drawdown_from_high: float | None = None
    single_day_spike_1y: float | None = None

    # 质量加分指标
    dividend_3y: bool | None = None
    payout_ratio: float | None = None
    annualized_volatility_12m: float | None = None
    fcf_to_net_profit: float | None = None

    # 筛选结果
    pass_count: int = 0
    total_rules: int = 0
    unknown_count: int = 0
    coverage: float = 0.0
    fail_reasons: list[str] = field(default_factory=list)
    passed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """转为可序列化字典（含筛选结论）。"""
        return {
            "ticker": self.ticker,
            "name": self.name,
            "sector": self.sector,
            "industry": self.industry,
            "market_cap": self.market_cap,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "dividend_yield": self.dividend_yield,
            "turnover_20d_avg": self.turnover_20d_avg,
            "turnover_rate_12m_avg": self.turnover_rate_12m_avg,
            "listing_days": self.listing_days,
            "is_hk_connect": self.is_hk_connect,
            "is_hkd": self.is_hkd,
            "is_common_stock": self.is_common_stock,
            "suspension_days_30d": self.suspension_days_30d,
            "has_risk_warning": self.has_risk_warning,
            "debt_to_asset": self.debt_to_asset,
            "non_gaap_profit_2y": self.non_gaap_profit_2y,
            "clean_audit_2y": self.clean_audit_2y,
            "operating_cashflow_3y": self.operating_cashflow_3y,
            "revenue_growth_3y": self.revenue_growth_3y,
            "gross_margin": self.gross_margin,
            "avg_roe_3y": self.avg_roe_3y,
            "top_shareholder_pct": self.top_shareholder_pct,
            "max_drawdown_12m": self.max_drawdown_12m,
            "rights_issues_12m": self.rights_issues_12m,
            "price": self.price,
            "drawdown_from_high": self.drawdown_from_high,
            "single_day_spike_1y": self.single_day_spike_1y,
            "dividend_3y": self.dividend_3y,
            "payout_ratio": self.payout_ratio,
            "annualized_volatility_12m": self.annualized_volatility_12m,
            "fcf_to_net_profit": self.fcf_to_net_profit,
            "pass_count": self.pass_count,
            "total_rules": self.total_rules,
            "unknown_count": self.unknown_count,
            "coverage": round(self.coverage, 4),
            "fail_reasons": "; ".join(self.fail_reasons),
            "passed": self.passed,
        }


@dataclass
class RuleVerdict:
    """单只股票的规则判定结果。"""

    passed: int = 0
    evaluated: int = 0
    unknown: int = 0
    fail_reasons: list[str] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        """已评估规则中的通过比例。"""
        return self.passed / self.evaluated if self.evaluated > 0 else 0.0

    @property
    def coverage(self) -> float:
        """已评估规则占全部规则的比例（数据完整度）。"""
        total = self.evaluated + self.unknown
        return self.evaluated / total if total > 0 else 0.0


__all__ = [
    "HKScreenResult",
    "RuleVerdict",
]
