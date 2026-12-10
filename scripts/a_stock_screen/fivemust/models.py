"""scripts.a_stock_screen.fivemust.models — 五必筛选结果数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any  # 行情/K 线/财务字段值类型混杂，Any 为合理


@dataclass
class FiveMustResult:
    """单只股票五必筛选结果"""

    code: str
    name: str = ""

    # 基础行情
    close: float | None = None
    market_cap: float | None = None

    # 条件 1：历史低位
    price_percentile: float | None = None  # 3 年分位数 0~1
    cond1_history_low: bool = False
    cond1_reason: str = ""

    # 条件 2：底部扎实
    volatility_20d: float | None = None
    return_5d: float | None = None
    cond2_bottom_solid: bool = False
    cond2_reason: str = ""

    # 条件 3：业绩优秀
    roe: float | None = None
    roe_excl: float | None = None
    net_profit_ttm: float | None = None
    operating_cash_flow: float | None = None
    cond3_performance: bool = False
    cond3_reason: str = ""

    # 条件 4：筹码集中（本地 K 线换手率，替代股东户数环比）
    turnover_rate_20d: float | None = None  # 近20日日均换手率
    share_cap_wan: float | None = None      # 总股本（万股，来自 share_cap_cache）
    market_cap_yi: float | None = None      # 总市值（亿元，本地估算）
    cond4_concentration: bool = False
    cond4_reason: str = ""

    # 条件 5：日K多头+突破
    ma5: float | None = None
    ma13: float | None = None
    ma20: float | None = None
    ma60: float | None = None
    high_20d: float | None = None
    cond5_breakout: bool = False
    cond5_reason: str = ""

    # 汇总
    pass_count: int = 0
    total_rules: int = 5
    fail_reasons: list[str] = field(default_factory=list)
    passed: bool = False

    @property
    def conditions_passed(self) -> int:
        return sum(
            1
            for c in (
                self.cond1_history_low,
                self.cond2_bottom_solid,
                self.cond3_performance,
                self.cond4_concentration,
                self.cond5_breakout,
            )
            if c
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "close": self.close,
            "market_cap": self.market_cap,
            "price_percentile": self.price_percentile,
            "cond1_history_low": self.cond1_history_low,
            "cond1_reason": self.cond1_reason,
            "volatility_20d": self.volatility_20d,
            "return_5d": self.return_5d,
            "cond2_bottom_solid": self.cond2_bottom_solid,
            "cond2_reason": self.cond2_reason,
            "roe": self.roe,
            "roe_excl": self.roe_excl,
            "net_profit_ttm": self.net_profit_ttm,
            "operating_cash_flow": self.operating_cash_flow,
            "cond3_performance": self.cond3_performance,
            "cond3_reason": self.cond3_reason,
            "turnover_rate_20d": self.turnover_rate_20d,
            "share_cap_wan": self.share_cap_wan,
            "market_cap_yi": self.market_cap_yi,
            "cond4_concentration": self.cond4_concentration,
            "cond4_reason": self.cond4_reason,
            "ma5": self.ma5,
            "ma13": self.ma13,
            "ma20": self.ma20,
            "ma60": self.ma60,
            "high_20d": self.high_20d,
            "cond5_breakout": self.cond5_breakout,
            "cond5_reason": self.cond5_reason,
            "pass_count": self.pass_count,
            "total_rules": self.total_rules,
            "fail_reasons": "; ".join(self.fail_reasons),
            "passed": self.passed,
        }
