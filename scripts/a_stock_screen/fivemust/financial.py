"""scripts.a_stock_screen.fivemust.financial — buffett_cache 财务数据读取。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .kline import _thscode


def _load_financial_cfo(
    conn_b: sqlite3.Connection, bare: str
) -> tuple[dict[str, Any] | None, float | None]:
    """从 buffett_cache 读取最新财务指标和经营现金流。

    - cache_financials: key 如 fin_600519.SH_2025-4，取 year-quarter 最大的一条
    - cache_cfo: key 如 cfo_600519.SH
    """
    thscode = _thscode(bare)
    fin_latest: dict[str, Any] | None = None
    cfo: float | None = None

    # 最新财务：按 key 中的 year-quarter 排序取最大
    rows = conn_b.execute(
        "SELECT key, data FROM cache_financials WHERE key LIKE ?",
        (f"fin_{thscode}_%",),
    ).fetchall()
    best_key = ""
    for key, data in rows:
        try:
            suffix = key.rsplit("_", 1)[-1]  # 2025-4
            y, q = suffix.split("-")
            yq = (int(y), int(q))
        except (ValueError, IndexError):
            continue
        if yq > (0, 0) and (not best_key or yq > _parse_yq(best_key)):
            best_key = key
            try:
                fin_latest = json.loads(data) if isinstance(data, str) else data
            except (json.JSONDecodeError, TypeError):
                fin_latest = None

    # 经营现金流
    row = conn_b.execute(
        "SELECT data FROM cache_cfo WHERE key = ?", (f"cfo_{thscode}",)
    ).fetchone()
    if row and row[0]:
        try:
            cfo_data = json.loads(row[0]) if isinstance(row[0], str) else row[0]
            cfo = cfo_data.get("cfo") if isinstance(cfo_data, dict) else None
        except (json.JSONDecodeError, TypeError):
            cfo = None

    return fin_latest, cfo


def _parse_yq(key: str) -> tuple[int, int]:
    """解析 key 中的 year-quarter，用于比较。"""
    try:
        suffix = key.rsplit("_", 1)[-1]
        y, q = suffix.split("-")
        return int(y), int(q)
    except (ValueError, IndexError):
        return (0, 0)


def _safe_float(val: Any) -> float | None:
    """安全转为 float，失败返回 None。"""
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
