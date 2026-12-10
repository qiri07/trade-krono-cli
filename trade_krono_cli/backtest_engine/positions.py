"""trade_krono_cli.backtest_engine.positions — 持仓开仓/平仓逻辑。

从 backtest_engine.py 拆分，专门负责持仓管理与交易成本计算。
"""

from __future__ import annotations

from trade_krono_cli.backtest_models import TradeRecord
from trade_krono_cli.risk_manager import calculate_position_size


def calculate_position_size_for_signal(
    ticker: str,
    signal: dict,
    portfolio_value: float,
) -> int:
    """计算建议买入股数。"""
    entry_price = signal.get("entry_price", 0)
    atr = signal.get("atr", 0)
    from trade_krono_cli.risk_manager.enums import SignalType as _SignalType

    signal_type = _SignalType(signal.get("signal_type", _SignalType.TREND_FOLLOWING.value))
    signal_score = signal.get("score", 0.5)

    if entry_price <= 0 or atr <= 0:
        return 0

    result = calculate_position_size(
        portfolio_value=portfolio_value,
        entry_price=entry_price,
        atr=atr,
        signal_type=signal_type,
        signal_score=signal_score,
    )
    return result.shares


def compute_trade_costs(
    cost: float,
    commission_rate: float,
    slippage_bps: float,
) -> tuple[float, float]:
    """计算佣金与滑点成本。

    Returns:
        (commission, slippage)
    """
    commission = cost * commission_rate
    slippage = cost * slippage_bps / 10000
    return commission, slippage


def open_position(
    engine,
    ticker: str,
    shares: int,
    entry_price: float,
    date: str,
    signal: dict,
):
    """开仓，更新 engine 状态并返回 TradeRecord。"""
    cost = shares * entry_price
    commission, slippage = compute_trade_costs(
        cost, engine.config.commission_rate, engine.config.slippage_bps
    )
    total_cost = cost + commission + slippage

    if total_cost > engine.current_cash:
        return TradeRecord(
            ticker=ticker,
            entry_date=date,
            entry_price=entry_price,
            shares=0,
        )

    engine.current_cash -= total_cost
    engine.current_positions[ticker] = {
        "shares": shares,
        "entry_price": entry_price,
        "entry_date": date,
        "signal_type": signal.get("signal_type", "trend_following"),
        "signal_score": signal.get("score", 0.5),
        "highest_price": entry_price,
        "current_price": entry_price,
        "stop_loss": signal.get("stop_loss"),
        "take_profit": signal.get("take_profit"),
    }

    return TradeRecord(
        ticker=ticker,
        entry_date=date,
        entry_price=entry_price,
        shares=shares,
        commission=commission,
        tax=0.0,
        slippage_cost=slippage,
        signal_type=signal.get("signal_type", "trend_following"),
        signal_score=signal.get("score", 0.5),
    )


def close_position(
    engine,
    ticker: str,
    exit_price: float,
    date: str,
    reason: str,
) -> TradeRecord:
    """平仓，更新 engine 状态并返回 TradeRecord。"""
    pos = engine.current_positions.pop(ticker, None)
    if not pos:
        return TradeRecord(ticker=ticker, entry_date=date, entry_price=0, shares=0)

    shares = pos["shares"]
    entry_date = pos["entry_date"]

    revenue = shares * exit_price
    commission = revenue * engine.config.commission_rate
    tax = revenue * engine.config.stamp_tax_rate
    slippage = revenue * engine.config.slippage_bps / 10000
    net_revenue = revenue - commission - tax - slippage

    cost_basis = shares * pos["entry_price"]
    pnl = net_revenue - cost_basis
    from datetime import datetime

    holding_days = (
        datetime.strptime(date, "%Y-%m-%d") - datetime.strptime(entry_date, "%Y-%m-%d")
    ).days

    engine.current_cash += net_revenue

    return TradeRecord(
        ticker=ticker,
        entry_date=entry_date,
        entry_price=pos["entry_price"],
        shares=shares,
        exit_date=date,
        exit_price=exit_price,
        pnl=pnl,
        pnl_pct=pnl / cost_basis if cost_basis > 0 else 0.0,
        holding_days=holding_days,
        commission=commission,
        tax=tax,
        slippage_cost=revenue * engine.config.slippage_bps / 10000,
        signal_type=pos.get("signal_type", ""),
        signal_score=pos.get("signal_score", 0.5),
    )


__all__ = [
    "calculate_position_size_for_signal",
    "compute_trade_costs",
    "open_position",
    "close_position",
]
