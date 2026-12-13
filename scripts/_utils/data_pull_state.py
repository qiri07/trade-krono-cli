"""scripts._utils.data_pull_state — 数据拉取进度持久化（断点续传）。

记录每轮统一数据拉取（unified_data_pull）的完成/失败 ticker 列表，
支持中断后 --resume 续传，避免重复拉取已完成的股票。

进度文件：outputs/results/data_pull_state_YYYYMMDD_<mode>.json

结构：
    {
        "date": "2026-12-11",
        "mode": "intraday",            # intraday | post_market | full
        "total": 5235,
        "completed": ["sh.600519", ...],
        "failed": ["sz.000016", ...],
        "failed_reasons": {"sz.000016": "无结果"},
        "updated_at": "2026-12-11T08:45:02.910"
    }
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

RESULTS_DIR = Path(
    os.getenv(
        "TRADING_KRONO_RESULTS_DIR",
        str(Path(__file__).resolve().parents[3] / "outputs" / "results"),
    )
)


def state_path(date_str: str, mode: str) -> Path:
    """返回指定日期与模式的进度文件路径。"""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    return RESULTS_DIR / f"data_pull_state_{date_str.replace('-', '')}_{mode}.json"


def load_state(path: Path) -> dict[str, Any]:
    """从给定路径加载进度状态；缺失或损坏时返回空模板。"""
    if not path.exists():
        return _empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_state()
    if not isinstance(data, dict):
        return _empty_state()
    return {
        "date": str(data.get("date", "")),
        "mode": str(data.get("mode", "")),
        "total": int(data.get("total", 0)),
        "completed": list(data.get("completed", [])),
        "failed": list(data.get("failed", [])),
        "failed_reasons": dict(data.get("failed_reasons", {})),
        "updated_at": str(data.get("updated_at", "")),
    }


def save_state(state: dict[str, Any], path: Path) -> None:
    """原子写入进度状态文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _empty_state() -> dict[str, Any]:
    return {
        "date": "",
        "mode": "",
        "total": 0,
        "completed": [],
        "failed": [],
        "failed_reasons": {},
        "updated_at": "",
    }


def mark_completed(state: dict[str, Any], ticker: str) -> None:
    """将 ticker 标记为已完成（从 failed 中移除，加入 completed）。"""
    completed: list[str] = state["completed"]
    failed: list[str] = state["failed"]
    if ticker not in completed:
        completed.append(ticker)
    if ticker in failed:
        failed.remove(ticker)
    state["failed_reasons"].pop(ticker, None)
    state["updated_at"] = datetime.now().isoformat()


def mark_failed(state: dict[str, Any], ticker: str, reason: str) -> None:
    """将 ticker 标记为失败（记录原因，不加入 completed）。"""
    failed: list[str] = state["failed"]
    if ticker not in failed:
        failed.append(ticker)
    state["failed_reasons"][ticker] = reason
    state["updated_at"] = datetime.now().isoformat()


def is_completed(state: dict[str, Any], ticker: str) -> bool:
    """判断 ticker 是否已完成。"""
    return ticker in state["completed"]


def get_pending(
    tickers: list[str],
    state: dict[str, Any],
    *,
    retry_failed: bool = False,
) -> list[str]:
    """返回待拉取的 ticker 列表。

    Args:
        tickers: 全量 ticker 列表。
        state: 进度状态。
        retry_failed: 为 True 时包含 previously failed 的 ticker（供 --resume 重试）。
    """
    completed_set: set[str] = set(state["completed"])
    if retry_failed:
        return [t for t in tickers if t not in completed_set]
    failed_set: set[str] = set(state["failed"])
    return [
        t for t in tickers if t not in completed_set and t not in failed_set
    ]


def get_failed(state: dict[str, Any]) -> list[str]:
    """返回失败 ticker 列表。"""
    return list(state["failed"])


__all__ = [
    "state_path",
    "load_state",
    "save_state",
    "mark_completed",
    "mark_failed",
    "is_completed",
    "get_pending",
    "get_failed",
]
