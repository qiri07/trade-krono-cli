"""trade_krono_cli.data_providers.tencent_provider.assemble — KlineData 组装。"""

from __future__ import annotations

from typing import Any

from trade_krono_cli.data_providers.base import KlineData
from trade_krono_cli.utils import pd_to_datetime_safe


def _assemble_kline(symbol: str, rows: list[dict[str, Any]]) -> KlineData:
    """把行字典组装为 KlineData（含成交额换算）。

    Args:
        symbol: tencent 规范化代码（如 ``sh600519``），用于成交量单位换算。
        rows: 行字典列表（``timestamp / open / high / low / close / volume``）。

    Returns:
        KlineData。
    """
    timestamps: list = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    amounts: list[float] = []
    for row in rows:
        close = row["close"]
        volume = row["volume"]
        is_csj = symbol[2:].startswith(("688", "689"))
        shares = volume * (1.0 if is_csj else 100.0)
        timestamps.append(row["timestamp"])
        opens.append(row["open"])
        highs.append(row["high"])
        lows.append(row["low"])
        closes.append(close)
        volumes.append(volume)
        amounts.append(close * shares)
    return KlineData(
        timestamps=pd_to_datetime_safe(timestamps),
        open=opens,
        high=highs,
        low=lows,
        close=closes,
        volume=volumes,
        amount=amounts,
    )


__all__ = [
    "_assemble_kline",
]
