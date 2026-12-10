"""scripts._utils.combined_stock_markdown — 综合选股 Markdown 报告生成子模块（包）。

核心逻辑已拆分到子模块：
  - constants：CLUSTER_LABELS / STATE_LABELS / STATE_ADVICE / INDICATOR_LABELS / RISK_LABELS / RISK_ORDER
  - utils：_fmt / _score_bar / _cluster_scores / _active_clusters
  - radar：_draw_line / render_cluster_radar
  - sections：render_market_state / render_factor_radar / render_candidates_table / render_risk_section / render_backtest_section
  - report：build_markdown_report / write_markdown_report
  - cli：main() 命令行入口

shim 脚本 scripts/combined_stock_markdown.py 仅保留 main() 入口与模块级名称绑定，
以保持 `patch.object(scripts.combined_stock_markdown, "name", ...)` 的
monkeypatch 契约与 `uv run python scripts/combined_stock_markdown.py` 的调用方式不变。
"""

from __future__ import annotations

from .cli import main  # noqa: F401
from .constants import (  # noqa: F401
    CLUSTER_LABELS,
    INDICATOR_LABELS,
    RISK_LABELS,
    RISK_ORDER,
    STATE_ADVICE,
    STATE_LABELS,
)
from .radar import render_cluster_radar  # noqa: F401
from .report import build_markdown_report, write_markdown_report  # noqa: F401
from .sections import (  # noqa: F401
    render_backtest_section,
    render_candidates_table,
    render_factor_radar,
    render_market_state,
    render_risk_section,
)
from .utils import (  # noqa: F401
    _active_clusters,
    _cluster_scores,
    _fmt,
    _score_bar,
)

__all__ = [
    "build_markdown_report",
    "write_markdown_report",
    "render_cluster_radar",
    "render_market_state",
    "render_factor_radar",
    "render_candidates_table",
    "render_risk_section",
    "render_backtest_section",
    "_fmt",
    "_score_bar",
    "_cluster_scores",
    "_active_clusters",
    "CLUSTER_LABELS",
    "STATE_LABELS",
    "STATE_ADVICE",
    "INDICATOR_LABELS",
    "RISK_LABELS",
    "RISK_ORDER",
    "main",
]
