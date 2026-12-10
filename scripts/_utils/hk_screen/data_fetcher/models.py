"""scripts._utils.hk_screen.data_fetcher.models — 港股原始数据模型与常量。

职责：
  · HKRawData 数据类：单只港股的原始筛选数据（缺失为 None，布尔未知为 None）
  · 全局常量（如 TRADING_DAYS_PER_YEAR）
"""

from __future__ import annotations

from dataclasses import dataclass

# 12 个月 / 1 年窗口统一使用 252 个交易日
TRADING_DAYS_PER_YEAR = 252


@dataclass
class HKRawData:
    """单只港股的原始数据（缺失为 ``None``，布尔未知为 ``None``）。"""

    ticker: str
    name: str = ""
    sector: str = ""
    industry: str = ""

    # 基础行情
    price: float | None = None
    market_cap: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    dividend_yield: float | None = None

    # 流动性
    turnover_20d_avg: float | None = None
    turnover_rate_12m_avg: float | None = None

    # 上市信息
    listing_date: str | None = None
    listing_days: int | None = None
    is_hk_connect: bool | None = None
    is_hkd: bool | None = None
    is_common_stock: bool | None = None

    # 停牌与监管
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
    drawdown_from_high: float | None = None
    single_day_spike_1y: float | None = None

    # 质量加分指标
    dividend_3y: bool | None = None
    payout_ratio: float | None = None
    annualized_volatility_12m: float | None = None
    fcf_to_net_profit: float | None = None
