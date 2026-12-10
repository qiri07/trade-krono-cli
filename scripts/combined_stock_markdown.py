#!/usr/bin/env python3
"""综合选股 Markdown 报告生成器。

把 ``combined_intersection_YYYYMMDD.json`` 的汇总结果渲染成人类可读的
Markdown 报告，包含：

  1. 市场状态解读（状态、置信度、6 项指标、当前因子簇权重）
  2. 因子簇雷达图（ASCII 雷达 + 数值条形图）
  3. 候选明细表（共振分、簇数、命中线、技术面、风控等级、回测摘要）
  4. 风控提示（分级统计 + 逐条风险告警）
  5. 回测汇总（覆盖率、平均收益、胜率、最大回撤）

本文件为向后兼容的薄 shim，核心编排逻辑 main() 保留于本文件，
以保持 `patch.object(scripts.combined_stock_markdown, "name", ...)` 的
monkeypatch 契约与 `uv run python scripts/combined_stock_markdown.py` 的
调用方式不变。纯逻辑已拆分至 scripts/_utils/combined_stock_markdown/
包的子模块（constants / utils / radar / sections / report / cli）。

用法：
    uv run python scripts/combined_stock_markdown.py --date 2026-11-27
    uv run python scripts/combined_stock_markdown.py --json <path> --out <dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils.combined_stock_markdown import (  # noqa: F401
    CLUSTER_LABELS,
    INDICATOR_LABELS,
    RISK_LABELS,
    RISK_ORDER,
    STATE_ADVICE,
    STATE_LABELS,
    _active_clusters,
    _cluster_scores,
    _fmt,
    _score_bar,
    build_markdown_report,
    main,
    render_backtest_section,
    render_candidates_table,
    render_cluster_radar,
    render_factor_radar,
    render_market_state,
    render_risk_section,
    write_markdown_report,
)

__all__ = [
    "_active_clusters",
    "_cluster_scores",
    "_fmt",
    "_score_bar",
    "build_markdown_report",
    "write_markdown_report",
    "render_cluster_radar",
    "render_market_state",
    "render_factor_radar",
    "render_candidates_table",
    "render_risk_section",
    "render_backtest_section",
    "CLUSTER_LABELS",
    "STATE_LABELS",
    "STATE_ADVICE",
    "INDICATOR_LABELS",
    "RISK_LABELS",
    "RISK_ORDER",
    "main",
]

if __name__ == "__main__":
    main()
