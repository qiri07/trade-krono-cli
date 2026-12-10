"""scripts._utils.combined_stock_analysis.payload — 构建汇总输出负载。

从 combined_stock_analysis.py 拆分，负责：
  - 单只候选 JSON 条目构造（_build_candidate_entry）
  - 汇总 JSON 公共字段构造（_build_out_payload）
  - 交集汇总 JSON 写出（_write_intersection_json）
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from loguru import logger

from scripts.combined_stock_cards import _get_stock_name_from_metadata
from scripts.combined_stock_models import StockCandidate


def _build_candidate_entry(c: StockCandidate) -> dict[str, object]:
    """构造单只候选的 JSON 条目（包含共振/风控/技术/基本面/回测）。"""
    entry: dict[str, object] = {
        "code": c.code,
        "hit_count": c.hit_count,
        "sources": list(c.sources),
    }
    if c.analysis is not None:
        entry.update(
            {
                **c.tech.to_payload(),
                **c.fund.to_payload(),
                "kronos": c.kronos_view.to_payload() if c.kronos is not None else None,
                "backtest": (
                    c.backtest.to_payload() if c.backtest is not None else None
                ),
            }
        )
    else:
        entry["name"] = _get_stock_name_from_metadata(c.code) or ""
        entry["trend"] = ""
        entry["ma_signal"] = ""
        entry["vol_signal"] = ""
        entry["score"] = 0
        entry["close"] = None
        entry["ma5"] = None
        entry["pe_ttm"] = None
        entry["pb"] = None
        entry["valuation_score"] = None
        entry["valuation_conclusion"] = ""
        entry["kronos"] = None
        entry["backtest"] = None

    # 新增：共振与风控数据
    if c.resonance_data:
        entry["resonance"] = c.resonance_data
    entry["risk_level"] = c.risk_level if c.risk_level else None
    entry["risk_alerts"] = c.risk_alerts if c.risk_alerts else []
    entry["filter_paths"] = c.filter_paths if c.filter_paths else []

    return entry


def _build_out_payload(
    *,
    date: str,
    source_sets: dict[str, set[str]],
    analyzed: list[StockCandidate],
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    """构建汇总 JSON 公共字段，由 replay 模式与主流程共用。

    统一输出 date / source_counts / analyzed，extra 字段由调用方补充。
    """
    payload: dict[str, object] = {
        "date": date,
        "source_counts": {k: len(v) for k, v in source_sets.items()},
        "analyzed": [_build_candidate_entry(c) for c in analyzed],
    }
    if extra:
        payload.update(extra)
    return payload


def _write_intersection_json(
    cands: list[StockCandidate],
    analyzed: list[StockCandidate],
    source_sets: dict[str, set[str]],
    args: argparse.Namespace,
    out_file: Path,
) -> None:
    """构造并写出交集汇总 JSON（所有候选均包含，未分析的补名称）。

    kronos / backtest 字段在 Step 5.5/5.6 之后已填充。

    Args:
        cands: 全量交集候选（已按命中条数排序）。
        analyzed: 已做技术分析的候选子集。
        source_sets: 各选股线命中代码集合。
        args: CLI 参数解析结果。
        out_file: 汇总 JSON 输出路径。
    """
    # 按交集次数降序排列，与飞书卡片展示顺序一致
    all_cands = sorted(cands, key=lambda c: -c.hit_count)
    out_payload = _build_out_payload(
        date=args.date,
        source_sets=source_sets,
        analyzed=all_cands,
        extra={
            "min_sources": args.min_sources,
            "intersection_total": len(cands),
            "analyzed_count": len(analyzed),
        },
    )
    out_file.write_text(
        json.dumps(out_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(
        f"💾 结果已保存: {out_file} （{len(all_cands)} 只候选，其中 {len(analyzed)} 只已技术分析）"
    )


__all__ = [
    "_build_candidate_entry",
    "_build_out_payload",
    "_write_intersection_json",
]
