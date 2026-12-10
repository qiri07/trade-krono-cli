"""TradingAgents 分析结果数据模型。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from trade_krono_cli.ta_decision import InvestmentDecision, Signal


@dataclass
class StockAnalysisResult:
    """单只股票的分析结果。"""

    ticker: str
    date: str
    signal: str | None = None
    confidence: float | None = None
    position_size: float | None = None
    reasoning: str | None = None
    reports: dict[str, str] = field(default_factory=dict)
    # 完整原始报告（永不截断，用于 RAG / 回测 / Agent memory）
    reports_raw: dict[str, str] = field(default_factory=dict)
    risk_assessment: str | None = None
    decision_raw: dict | None = None
    error: str | None = None
    elapsed_sec: float = 0.0

    # 新增：标准化投资决断（由 DecisionAdapter 解析生成）
    investment_decision: InvestmentDecision | None = None
    # 新增：TradingAgents 原始 final_state（供 Committee 使用）
    final_state: dict | None = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.investment_decision is not None:
            d["investment_decision"] = self.investment_decision.to_dict()
        return d

    @property
    def decision(self) -> InvestmentDecision:
        """便捷访问：优先返回结构化 decision，fallback 到 legacy 字段。"""
        if self.investment_decision is not None:
            return self.investment_decision
        # fallback：从 legacy 字段构造
        sig = Signal(self.signal) if self.signal else Signal.HOLD
        return InvestmentDecision(
            signal=sig,
            confidence=self.confidence or 50.0,
            thesis=self.reasoning or "",
        )

    def is_buy(self, min_confidence: float = 30.0) -> bool:
        d = self.decision
        return (
            d.signal in (Signal.BUY, Signal.OVERWEIGHT)
            and d.confidence >= min_confidence
            and self.error is None
        )


__all__ = ["StockAnalysisResult"]
