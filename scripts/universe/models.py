"""scripts.universe.models — 股票池过滤的数据模型。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any  # TickerMetrics 字段值类型混杂（float/int/str/None/bool），Any 为合理

from .constants import DEFAULT_MIN_MARKET_CAP_YI


@dataclass(frozen=True)
class UniverseRules:
    """前置过滤阈值（CLI 可覆盖，写入快照便于审计）。"""

    min_market_cap_yi: float = DEFAULT_MIN_MARKET_CAP_YI
    min_listing_days: int = 30
    min_listing_bars: int = 20
    max_suspension_days_30d: int = 5
    min_price: float = 3.0
    min_avg_amount_20d: float = 50_000_000.0
    max_stale_calendar_days: int = 5
    require_market_cap: bool = False

    # ── 分行业财务筛选（默认开启，对前置股票池做二次细筛）─────────────
    enable_industry_screen: bool = True
    """是否启用分行业财务筛选（稳定盈利 / 重资产周期两套）。"""
    # 第一套：稳定盈利行业阈值
    pe_max_stable: float = 30.0
    """稳定盈利行业 PE(TTM) 上限。"""
    pe_percentile_max_stable: float = 30.0
    """稳定盈利行业 PE 近5年分位上限（0-100）。"""
    cfo_net_profit_min_stable: float = 0.8
    """稳定盈利行业 经营现金流/净利润 下限。"""
    # 第二套：重资产周期行业阈值
    pb_max_cycle: float = 1.0
    """周期行业 PB 上限。"""
    pb_percentile_max_cycle: float = 20.0
    """周期行业 PB 近5年分位上限（0-100）。"""
    pcf_max_cycle: float = 8.0
    """周期行业 PCF(TTM) 上限。"""
    ev_ebitda_max_cycle: float = 5.0
    """周期行业 EV/EBITDA 上限。"""
    dividend_yield_min_cycle: float = 3.0
    """周期行业 股息率(TTM) 下限（%）。"""
    debt_to_asset_max_cycle: float = 70.0
    """周期行业 资产负债率 上限（%）。"""
    roe_median_min_cycle: float = 5.0
    """周期行业 近5-10年ROE中位数 下限（%）。"""
    roe_median_exclude_cycle: float = 3.0
    """周期行业 长期ROE中位数低于此值直接剔除（%）。"""

    def to_dict(self) -> dict[str, float | int | bool]:
        """转为可 JSON 序列化的字典。"""
        return asdict(self)


@dataclass
class TickerMetrics:
    """单只股票的过滤指标（市值/名称来自实时行情，其余来自本地 K 线）。"""

    ticker: str
    name: str = ""
    bars: int = 0
    last_date: str = ""
    close: float | None = None
    avg_amount_20d: float | None = None
    suspension_days_30d: int = 0
    market_cap_yi: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    turnover: float | None = None
    listing_days: int | None = None
    # ── 行业 / 财务字段（分行业筛选所需）──────────────────────────
    industry: str | None = None  # 所属行业（akshare 行业名称）
    ps_ttm: float | None = None  # 市销率 TTM
    pcf_ttm: float | None = None  # 市现率 TTM
    ev_ebitda: float | None = None  # EV/EBITDA
    dividend_yield: float | None = None  # 股息率 TTM（%）
    fcf_3y_sum: float | None = None  # 近3年自由现金流累计（operating_cashflow - capex）
    net_profit: float | None = None  # 最新净利润（元，用于低净利过滤）
    parent_net_profit: float | None = None  # 最新归母净利润（元，用于低净利过滤）
    debt_to_asset: float | None = None  # 资产负债率（%）
    roe_median_5y_10y: float | None = None  # 近5-10年 ROE 中位数（%）
    pe_percentile_5y: float | None = None  # PE 近5年历史分位（0-100）
    pb_percentile_5y: float | None = None  # PB 近5年历史分位（0-100）
    net_profit_3y_all_positive: bool | None = None  # 扣非净利连续3年是否全为正
    operating_cashflow_3y_sum_positive: bool | None = None  # 近3年经营现金流累计是否>0
    dividend_3y_consecutive: bool | None = None  # 是否连续3年分红
    industry_camp: str | None = None  # "stable" | "cycle" | "other"
    reasons: list[str] = field(default_factory=list)
    health_score: float = 100.0  # 股票健康度评分（0-100，越高越健康）

    @property
    def passed(self) -> bool:
        """无任何剔除原因即通过。"""
        return not self.reasons

    def to_dict(self) -> dict[str, Any]:
        """转为可 JSON 序列化的字典。"""
        return {
            "name": self.name,
            "bars": self.bars,
            "last_date": self.last_date,
            "close": self.close,
            "avg_amount_20d": self.avg_amount_20d,
            "suspension_days_30d": self.suspension_days_30d,
            "market_cap_yi": self.market_cap_yi,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "turnover": self.turnover,
            "listing_days": self.listing_days,
            # 财务 / 行业字段
            "industry": self.industry,
            "ps_ttm": self.ps_ttm,
            "pcf_ttm": self.pcf_ttm,
            "ev_ebitda": self.ev_ebitda,
            "dividend_yield": self.dividend_yield,
            "debt_to_asset": self.debt_to_asset,
            "roe_median_5y_10y": self.roe_median_5y_10y,
            "pe_percentile_5y": self.pe_percentile_5y,
            "pb_percentile_5y": self.pb_percentile_5y,
            "net_profit": self.net_profit,
            "parent_net_profit": self.parent_net_profit,
            "net_profit_3y_all_positive": self.net_profit_3y_all_positive,
            "operating_cashflow_3y_sum_positive": self.operating_cashflow_3y_sum_positive,
            "dividend_3y_consecutive": self.dividend_3y_consecutive,
            "industry_camp": self.industry_camp,
            "reasons": self.reasons,
        }
