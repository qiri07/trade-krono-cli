"""trade_krono_cli.risk_manager.assess_signal_risk — 单只信号风险等级评估。"""

from __future__ import annotations

from trade_krono_cli.market_state import MarketState

from .enums import RiskLevel, SignalType
from .models import RiskAlert


def assess_signal_risk(
    ticker: str,
    signal_type: SignalType,
    technical_score: float,  # 0-1 技术面评分
    fundamental_score: float | None = None,  # 0-1 基本面评分
    market_state: MarketState = MarketState.SIDEWAYS,
) -> tuple[RiskLevel, list[RiskAlert]]:
    """
    评估单只信号的风险等级。

    Returns:
        (overall_risk_level, alerts)
    """
    alerts = []
    risk_score = 0.0

    # 技术面评分权重
    if technical_score < 0.3:
        risk_score += 0.4
        alerts.append(
            RiskAlert(
                level=RiskLevel.HIGH,
                message=f"技术面评分过低: {technical_score:.2f}",
                ticker=ticker,
                metric="technical_score",
                value=technical_score,
                threshold=0.3,
            )
        )
    elif technical_score < 0.5:
        risk_score += 0.2
        alerts.append(
            RiskAlert(
                level=RiskLevel.MEDIUM,
                message=f"技术面评分偏弱: {technical_score:.2f}",
                ticker=ticker,
                metric="technical_score",
                value=technical_score,
                threshold=0.5,
            )
        )

    # 基本面评分（如有）
    if fundamental_score is not None and fundamental_score < 0.3:
        risk_score += 0.3
        alerts.append(
            RiskAlert(
                level=RiskLevel.HIGH,
                message=f"基本面评分过低: {fundamental_score:.2f}",
                ticker=ticker,
                metric="fundamental_score",
                value=fundamental_score,
                threshold=0.3,
            )
        )

    # 信号类型风险
    high_risk_signals = [SignalType.INTRADAY, SignalType.BREAKOUT]
    if signal_type in high_risk_signals:
        risk_score += 0.1

    # 市场状态风险
    if market_state == MarketState.BEAR:
        risk_score += 0.2
        alerts.append(
            RiskAlert(
                level=RiskLevel.MEDIUM,
                message="处于熊市环境，系统性风险较高",
                ticker=ticker,
                metric="market_state",
                value=1.0,
                threshold=0.0,
            )
        )
    elif market_state == MarketState.SIDEWAYS:
        risk_score += 0.1

    # 综合风险等级
    if risk_score >= 0.6:
        overall = RiskLevel.CRITICAL
    elif risk_score >= 0.4:
        overall = RiskLevel.HIGH
    elif risk_score >= 0.2:
        overall = RiskLevel.MEDIUM
    else:
        overall = RiskLevel.LOW

    return overall, alerts


__all__ = [
    "assess_signal_risk",
]
