"""scripts._utils.valuation.models — 估值评估结果数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ValuationResult:
    """单只股票的估值评估结果。"""

    ticker: str
    name: str
    current_price: float
    pe_ttm: float | None
    pb: float | None
    roe: float | None
    dividend_yield: float | None  # 股息率（%）
    eps_ttm: float | None
    book_value_per_share: float | None  # 每股净资产

    # 历史分位
    pe_percentile: float | None  # 0-100，越小越低估
    pb_percentile: float | None

    # 建议买入价
    graham_price: float | None  # Graham 公式计算
    pe_median_price: float | None  # 基于历史 PE 中位数
    dcf_price: float | None  # 股息折现法（仅金融/消费）
    combined_price: float | None  # 综合建议买入价

    # 安全边际
    safety_margin_pct: float | None  # 相对于当前价的安全边际
    upside_pct: float | None  # 上涨空间（%）

    # 综合评分
    valuation_score: float  # 0-100，越高越值得买入

    # 评估结论
    conclusion: str = ""  # 文字结论
    methods_used: list[str] = field(default_factory=list)  # 使用了哪些定价方法
    notes: str = ""  # 备注说明
