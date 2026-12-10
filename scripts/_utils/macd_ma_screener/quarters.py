"""scripts._utils.macd_ma_screener.quarters — 财务报告期生成。"""

from __future__ import annotations


def _recent_quarters(anchor_date: str) -> list[str]:
    """生成以 anchor_date 为基准的最近 4 个财务报告期（YYYY-N 格式）。"""
    year = int(anchor_date[:4])
    month = int(anchor_date[5:7])
    quarter = (month - 1) // 3 + 1
    seq: list[tuple[int, int]] = []
    y, q = year, quarter
    for _ in range(4):
        seq.append((y, q))
        q -= 1
        if q == 0:
            q = 4
            y -= 1
    return [f"{yy}-{qq}" for yy, qq in seq]
