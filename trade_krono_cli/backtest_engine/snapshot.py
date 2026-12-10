"""trade_krono_cli.backtest_engine.snapshot — 每日组合快照。

从 backtest_engine.py 拆分，专门负责每日净值、回撤、持仓明细快照。
"""

from __future__ import annotations

from trade_krono_cli.backtest_engine.stops import get_price
from trade_krono_cli.backtest_models import DailyPortfolioSnapshot


def update_daily_snapshot(
    engine,
    date: str,
    price_data: dict,
) -> DailyPortfolioSnapshot:
    """更新每日组合快照。"""
    positions_value = 0.0
    position_details = {}

    for ticker, pos in engine.current_positions.items():
        current_price = get_price(ticker, date, price_data, "close")
        if current_price:
            pos["current_price"] = current_price
            value = pos["shares"] * current_price
            positions_value += value
            position_details[ticker] = {
                "shares": pos["shares"],
                "price": current_price,
                "value": value,
                "entry_price": pos["entry_price"],
                "unrealized_pnl_pct": (
                    (current_price - pos["entry_price"]) / pos["entry_price"]
                ),
            }

    total_value = engine.current_cash + positions_value
    prev_total = engine.equity_curve[-1] if engine.equity_curve else engine.config.initial_capital
    daily_return = (total_value / prev_total - 1) if prev_total > 0 else 0.0

    # 计算回撤
    peak = max(engine.equity_curve) if engine.equity_curve else total_value
    drawdown = (peak - total_value) / peak if peak > 0 else 0.0

    snapshot = DailyPortfolioSnapshot(
        date=date,
        cash=engine.current_cash,
        positions_value=positions_value,
        total_value=total_value,
        daily_return=daily_return,
        cumulative_return=(total_value / engine.config.initial_capital - 1),
        drawdown=drawdown,
        positions=position_details,
    )

    engine.daily_snapshots.append(snapshot)
    engine.equity_curve.append(total_value)
    engine.daily_returns.append(daily_return)

    return snapshot


__all__ = [
    "update_daily_snapshot",
]
