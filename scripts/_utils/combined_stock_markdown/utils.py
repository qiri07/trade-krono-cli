"""combined_stock_markdown 通用工具函数。"""

from __future__ import annotations

from typing import Any

from .constants import CLUSTER_LABELS


def _fmt(value: Any, digits: int = 2, suffix: str = "") -> str:
    """安全格式化数值，None/非数值返回占位符。"""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}{suffix}"
    return str(value)


def _score_bar(score: float, width: int = 10) -> str:
    """把 0-1 的得分渲染为 ``█████░░░░░`` 形式的条形图。"""
    ratio = max(0.0, min(1.0, float(score)))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


def _cluster_scores(entry: dict[str, Any]) -> dict[str, float]:
    """提取单只候选的各因子簇原始得分（0-1）。"""
    resonance = entry.get("resonance") or {}
    details = resonance.get("cluster_details") or {}
    scores: dict[str, float] = {}
    for key in CLUSTER_LABELS:
        detail = details.get(key) or {}
        scores[key] = float(detail.get("raw_score") or 0.0)
    return scores


def _active_clusters(entry: dict[str, Any]) -> list[str]:
    """返回命中的因子簇（中文标签）。"""
    resonance = entry.get("resonance") or {}
    details = resonance.get("cluster_details") or {}
    active = [
        CLUSTER_LABELS.get(key, key)
        for key, detail in details.items()
        if isinstance(detail, dict) and int(detail.get("hit_count") or 0) > 0
    ]
    return active
