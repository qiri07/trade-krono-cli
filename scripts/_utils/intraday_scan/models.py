"""scripts/_utils/intraday_scan/models.py — 盘中扫描结果数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any  # detail 存放各信号异构数值（MA5/DIF/价格等），值类型不固定


@dataclass
class IntradayResult:
    """单只股票的盘中扫描结果。"""

    ticker: str
    name: str = ""
    is_etf: bool = False
    price: float | None = None
    signals: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
