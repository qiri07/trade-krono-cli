"""scripts._utils.combined_stock_analysis.details — 明细数据加载。

从 combined_stock_analysis.py 拆分，负责从 combined_intersection JSON
读取 analyzed 明细并还原为 StockCandidate 对象。
"""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

from scripts.combined_stock_collect import _normalize_code
from scripts.combined_stock_models import StockCandidate

from .helpers import _as_int, _backtest_from_payload, _kronos_from_payload


def load_analyzed_details(
    path: Path, date_str: str
) -> dict[str, StockCandidate]:
    """读取 combined_intersection JSON 中的 analyzed 明细，供卡片前 10 名展示。

    Args:
        path: ``outputs/results/combined_intersection_<YYYYMMDD>.json``。
        date_str: 日期字符串（YYYY-MM-DD），用于还原 Kronos 结果。

    Returns:
        ``{裸代码 与 带前缀 ticker: StockCandidate}`` 双键索引；文件缺失返回空字典。
    """
    if not path.exists():
        logger.warning(f"⚠️ 明细文件缺失：{path}，前 10 名仅显示名称与交集次数")
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"⚠️ 明细文件解析失败：{path}，{e}")
        return {}

    analyzed = data.get("analyzed", []) if isinstance(data, dict) else []
    details: dict[str, StockCandidate] = {}
    for item in analyzed:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        sources = [str(s) for s in item.get("sources") or []]
        cand = StockCandidate(
            code=code,
            hit_count=_as_int(item, "hit_count"),
            sources=sources,
            analysis={
                "name": str(item.get("name") or ""),
                "trend": str(item.get("trend") or ""),
                "ma_signal": str(item.get("ma_signal") or ""),
                "vol_signal": str(item.get("vol_signal") or ""),
                "score": item.get("score", 0),
                "pe_ttm": item.get("pe_ttm"),
                "pb": item.get("pb"),
                "valuation_score": item.get("valuation_score"),
                "valuation_conclusion": str(item.get("valuation_conclusion") or ""),
            },
        )
        cand.kronos = _kronos_from_payload(item.get("kronos"), code, date_str)
        cand.backtest = _backtest_from_payload(item.get("backtest"))
        details[code] = cand
        prefixed = _normalize_code(code)
        if prefixed is not None:
            details.setdefault(prefixed, cand)
    logger.info(f"📄 已加载明细：{len(analyzed)} 只（{path.name}）")
    return details


__all__ = [
    "load_analyzed_details",
]
