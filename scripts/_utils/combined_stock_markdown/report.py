"""combined_stock_markdown 报告构建与写出。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

from scripts._utils import is_post_close_trading_window

from .constants import STATE_LABELS
from .sections import (
    render_backtest_section,
    render_candidates_table,
    render_factor_radar,
    render_market_state,
    render_risk_section,
)
from .utils import _fmt


def build_markdown_report(payload: dict[str, Any], top_radar: int = 5) -> str:
    """把汇总 JSON 负载渲染成完整 Markdown 报告文本。"""
    date = str(payload.get("date") or "")
    analyzed = payload.get("analyzed") or []
    ms = payload.get("market_state") or {}

    header = [
        f"# 多因子共振综合选股报告 · {date}".rstrip(),
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 候选数量：**{len(analyzed)}**",
        f"- 过滤门槛：min_score={_fmt(payload.get('min_score'), 2)}，"
        f"min_clusters={_fmt(payload.get('min_clusters'), 0)}，"
        f"min_sources={_fmt(payload.get('min_sources'), 0)}",
        f"- 市场状态：`{ms.get('state', '—')}`"
        f"（{STATE_LABELS.get(str(ms.get('state')), '—')}，"
        f"置信度 {_fmt(ms.get('confidence'), 2)}）",
        "",
        "---",
        "",
    ]

    if is_post_close_trading_window():
        header.extend(
            [
                "> 🕐 当前处于**盘后固定价格交易**窗口（15:05-15:30）："
                "可申报以当日收盘价买卖，适合执行本报告信号。",
                "",
                "---",
                "",
            ]
        )

    body: list[str] = []
    body += render_market_state(payload)
    body += render_factor_radar(payload, top_n=top_radar)
    body += render_candidates_table(payload)
    body += render_risk_section(payload)
    body += render_backtest_section(payload)

    footer = [
        "---",
        "",
        "_本报告由 `scripts/combined_stock_markdown.py` 自动生成，"
        "仅供研究参考，不构成投资建议。_",
        "",
    ]
    return "\n".join(header + body + footer)


def write_markdown_report(
    payload: dict[str, Any],
    out_dir: Path | str,
    top_radar: int = 5,
) -> Path:
    """写出 ``combined_intersection_YYYYMMDD.md`` 并返回路径。"""
    date = str(payload.get("date") or "")
    dc = date.replace("-", "")
    out_path = Path(out_dir) / f"combined_intersection_{dc}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_markdown_report(payload, top_radar=top_radar), encoding="utf-8")
    logger.info(f"📝 Markdown 报告已生成: {out_path}")
    return out_path
