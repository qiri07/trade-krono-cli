"""trade_krono_cli.backtest_engine.stops — 止损止盈检查与价格查找。

从 backtest_engine.py 拆分，专门负责价格查找与止损/止盈条件判断。
"""

from __future__ import annotations


def get_price(
    ticker: str,
    date: str,
    price_data: dict,
    field: str = "close",
):
    """获取某日某字段价格。"""
    df = price_data.get(ticker)
    if df is None:
        return None
    row = df[df["date"] == date]
    if row.empty:
        return None
    return float(row.iloc[0][field])


def check_stop_loss_take_profit(
    ticker: str,
    pos: dict,
    date: str,
    price_data: dict,
) -> bool:
    """检查止损止盈条件。"""
    current_price = get_price(ticker, date, price_data, "close")
    if current_price is None:
        return False

    # 更新最高价
    if current_price > pos.get("highest_price", 0):
        pos["highest_price"] = current_price

    # 检查止损
    stop_loss = pos.get("stop_loss")
    if stop_loss and current_price <= stop_loss:
        return True

    # 检查止盈
    take_profit = pos.get("take_profit")
    if take_profit and current_price >= take_profit:
        return True

    # 移动止损（简化）
    return "trailing_stop" in pos and current_price <= pos["trailing_stop"]


__all__ = [
    "get_price",
    "check_stop_loss_take_profit",
]
