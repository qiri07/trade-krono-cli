"""scripts/_utils/intraday_scan/schedule.py — 交易日/交易时段判断与参考 K 线索引。"""

from __future__ import annotations

from datetime import datetime

from scripts._utils.intraday_scan.constants import (
    _REF_IDX,
    _TRADING_END,
    _TRADING_START,
)


def is_trading_day(now: datetime | None = None) -> bool:
    """判断给定时间是否为 A 股交易日（周一~周五；节假日不做精确节假日校准，宽松放行工作日）。

    Args:
        now: 可选指定判定时间（默认当前时间）。

    Returns:
        True 为交易日，False 为周末等非交易日。
    """
    dt = now if now is not None else datetime.now()
    return dt.weekday() < 5


def is_trading_hours(now: datetime | None = None) -> bool:
    """判断当前是否处于 A 股交易时间（9:30-15:00）。

    盘中时间内，最后一根 K 线仍在形成，判断信号应使用倒数第 2 根已收盘 bar。
    收盘后，最后一根 K 线已完成，可使用倒数第 1 根。
    """
    if not is_trading_day(now):
        return False
    dt = now if now is not None else datetime.now()
    start_h, start_m = map(int, _TRADING_START.split(":"))
    end_h, end_m = map(int, _TRADING_END.split(":"))
    start_time = dt.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
    end_time = dt.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    return start_time <= dt < end_time


def get_ref_idx(now: datetime | None = None) -> int:
    """根据当前是否在交易时间内，返回应使用的 K 线索引。

    - 盘中（9:30-15:00）：返回 -2（最后一根未完成，使用倒数第2根）
    - 收盘后/非交易时间：返回 -1（最后一根已完成，使用倒数第1根）
    """
    if is_trading_hours(now):
        return _REF_IDX
    return -1
