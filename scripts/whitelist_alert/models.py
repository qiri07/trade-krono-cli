from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class StockAlert:
    """单只股票的告警结果。"""

    ticker: str
    name: str
    alerts: list[str] = field(default_factory=list)
    pe: float | None = None
    pb: float | None = None
    roe: float | None = None
    debt_to_asset: float | None = None
    cash_flow_yi: float | None = None
    pct_change: float | None = None
    close: float | None = None
    avg_amount_20d_yi: float | None = None
    market_cap_yi: float | None = None
    suspended: bool = False
    volume_zero: bool = False
    limit_up: bool = False
    limit_down: bool = False
    industry_code: str | None = None  # 证监会行业代码（如 J66 货币金融服务）
    is_financial: bool = False  # 是否为金融行业（申万一级行业金融类）
    change: str = ""

    @property
    def has_alert(self) -> bool:
        return bool(self.alerts)
