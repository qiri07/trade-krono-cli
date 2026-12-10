"""trade_krono_cli.backtest_engine.execution — 交易执行逻辑。

从 backtest_engine.py 拆分，专门负责买卖信号的执行、止损止盈检查。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trade_krono_cli.backtest_models import TradeRecord

from trade_krono_cli.backtest_engine.positions import (
    calculate_position_size_for_signal,
    close_position,
    open_position,
)
from trade_krono_cli.backtest_engine.signals import (
    calculate_signals,  # noqa: F401  (re-export convenience)
)
from trade_krono_cli.backtest_engine.stops import check_stop_loss_take_profit, get_price


def execute_trades(
    engine,
    signals: dict,
    date: str,
    price_data: dict,
) -> list[TradeRecord]:
    """执行当日交易（买入/卖出）。"""
    executed = []
    portfolio_value = engine.current_cash + sum(
        pos["shares"] * pos["current_price"] for pos in engine.current_positions.values()
    )

    # 1. 处理卖出信号
    for ticker, pos in list(engine.current_positions.items()):
        sig = signals.get(ticker, {})
        if sig.get("signal") == -1:  # 卖出信号
            exit_price = get_price(ticker, date, price_data, "close")
            if exit_price:
                trade = close_position(engine, ticker, exit_price, date, "signal_exit")
                executed.append(trade)

        # 检查止损止盈
        elif check_stop_loss_take_profit(ticker, pos, date, price_data):
            exit_price = get_price(ticker, date, price_data, "close")
            if exit_price:
                trade = close_position(engine, ticker, exit_price, date, "stop_loss_tp")
                executed.append(trade)

    # 2. 处理买入信号
    current_positions_count = len(engine.current_positions)
    available_slots = engine.config.max_positions - current_positions_count

    if available_slots > 0:
        # 按信号得分排序
        buy_candidates = [
            (t, s) for t, s in signals.items() if s.get("signal") == 1 and t not in engine.current_positions
        ]
        buy_candidates.sort(key=lambda x: -x[1].get("score", 0))

        for ticker, sig in buy_candidates[:available_slots]:
            entry_price = get_price(ticker, date, price_data, "open")
            if entry_price and entry_price > 0:
                shares = calculate_position_size_for_signal(ticker, sig, portfolio_value)
                if shares > 0:
                    trade = open_position(engine, ticker, shares, entry_price, date, sig)
                    executed.append(trade)

    return executed


__all__ = [
    "execute_trades",
]
