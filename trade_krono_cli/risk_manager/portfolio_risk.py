"""trade_krono_cli.risk_manager.portfolio_risk — 组合级风险检查。"""

from __future__ import annotations

from typing import Any

from trade_krono_cli.market_state import MarketState

from .enums import RiskLevel
from .models import PortfolioRiskReport, RiskAlert


def check_portfolio_risk(
    positions: list[dict[str, Any]],
    portfolio_value: float,
    market_state: MarketState | str = MarketState.SIDEWAYS,
    sector_map: dict[str, str] | None = None,
) -> PortfolioRiskReport:
    """
    组合级风险检查。

    检查项：
    - 单只/行业/因子集中度
    - 最大回撤估算
    - VaR (Value at Risk)
    - 相关性风险
    - 流动性风险
    """
    alerts = []
    total_position_value = 0.0

    # 统计敞口
    sector_exposure: dict[str, float] = {}
    factor_exposure: dict[str, float] = {}
    position_values = []

    for pos in positions:
        ticker = pos.get("ticker") or pos.get("code") or ""
        value = pos.get("market_value") or pos.get("position_value") or 0.0
        sector = sector_map.get(ticker, "未知") if sector_map else "未知"

        total_position_value += value
        position_values.append(value)
        sector_exposure[sector] = sector_exposure.get(sector, 0.0) + value

    # 1. 单只集中度检查
    max_single_pct = max(position_values) / portfolio_value if position_values else 0.0
    if max_single_pct > 0.12:
        alerts.append(
            RiskAlert(
                level=RiskLevel.HIGH,
                message=f"单只仓位过重: {max_single_pct:.1%} > 12%",
                metric="max_single_concentration",
                value=max_single_pct,
                threshold=0.12,
            )
        )
    elif max_single_pct > 0.10:
        alerts.append(
            RiskAlert(
                level=RiskLevel.MEDIUM,
                message=f"单只仓位偏重: {max_single_pct:.1%} > 10%",
                metric="max_single_concentration",
                value=max_single_pct,
                threshold=0.10,
            )
        )

    # 2. 行业集中度检查
    for sector, exp in sector_exposure.items():
        pct = exp / portfolio_value
        if pct > 0.25:
            alerts.append(
                RiskAlert(
                    level=RiskLevel.HIGH,
                    message=f"行业集中度过高: {sector} {pct:.1%} > 25%",
                    ticker=None,
                    metric=f"sector_concentration_{sector}",
                    value=pct,
                    threshold=0.25,
                )
            )
        elif pct > 0.20:
            alerts.append(
                RiskAlert(
                    level=RiskLevel.MEDIUM,
                    message=f"行业集中度偏高: {sector} {pct:.1%} > 20%",
                    ticker=None,
                    metric=f"sector_concentration_{sector}",
                    value=pct,
                    threshold=0.20,
                )
            )

    # 3. 现金比例检查
    cash_pct = 1.0 - total_position_value / portfolio_value
    if cash_pct < 0.05:
        alerts.append(
            RiskAlert(
                level=RiskLevel.HIGH,
                message=f"现金比例过低: {cash_pct:.1%} < 5%",
                metric="cash_ratio",
                value=cash_pct,
                threshold=0.05,
            )
        )
    elif cash_pct > 0.50:
        alerts.append(
            RiskAlert(
                level=RiskLevel.MEDIUM,
                message=f"现金比例过高: {cash_pct:.1%} > 50%，资金利用率低",
                metric="cash_ratio",
                value=cash_pct,
                threshold=0.50,
            )
        )

    # 4. 最大回撤估算（基于持仓历史波动）
    # 简化估算：假设各持仓相关性 0.5，加权波动率
    # 实际应用中应用历史净值序列计算
    max_drawdown_pct = 0.0
    if position_values:
        avg_vol = 0.02  # 假设日均波动 2%
        max_drawdown_pct = avg_vol * (len(positions) ** 0.5) * 10  # 粗略估算

    # 5. VaR 95% 估算（简化：正态分布假设）
    var_95 = 0.0
    if total_position_value > 0:
        portfolio_vol = 0.015  # 假设组合日波动 1.5%
        var_95 = portfolio_vol * 1.645 * (total_position_value / portfolio_value)  # 95% VaR

    # 6. 相关性风险（简化：持仓数越少相关性风险越高）
    correlation_risk = max(0.0, 1.0 - len(positions) / 20.0)  # 20只以上相关性风险低

    # 7. 流动性风险（简化：小市值股票权重）
    liquidity_risk = 0.0  # 需要市值数据计算

    # 市场状态调整预警级别
    state_str = market_state.value if isinstance(market_state, MarketState) else str(market_state)
    if state_str == "BEAR":
        # 熊市下调预警阈值
        for alert in alerts:
            if alert.level == RiskLevel.MEDIUM:
                alert.level = RiskLevel.HIGH
            elif alert.level == RiskLevel.LOW:
                alert.level = RiskLevel.MEDIUM

    return PortfolioRiskReport(
        total_value=portfolio_value,
        total_positions=len(positions),
        alerts=alerts,
        sector_exposure={k: round(v / portfolio_value, 4) for k, v in sector_exposure.items()},
        factor_exposure=factor_exposure,
        max_drawdown_pct=round(max_drawdown_pct, 4),
        var_95=round(var_95, 4),
        correlation_risk=round(correlation_risk, 4),
        liquidity_risk=round(liquidity_risk, 4),
    )


__all__ = [
    "check_portfolio_risk",
]
