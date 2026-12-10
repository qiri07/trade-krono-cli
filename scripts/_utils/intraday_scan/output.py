"""scripts/_utils/intraday_scan/output.py — 盘中扫描结果输出（Rich 表格 / 飞书卡片 / JSON）。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any  # JSON 负载值为异构类型（价格/数值/列表等）

from rich.table import Table

from scripts._utils.intraday_scan.constants import _MODE_TO_SIGNALS, _SIGNAL_LABELS
from scripts._utils.intraday_scan.models import IntradayResult


def _build_rich_table(results: list[IntradayResult]) -> Table:
    """构建 Rich 表格。"""
    table = Table(title="盘中技术信号", show_lines=False)
    table.add_column("代码", style="bold", no_wrap=True)
    table.add_column("名称", width=10, no_wrap=True)
    table.add_column("当前价", justify="right")
    table.add_column("命中信号", width=32, no_wrap=True)
    table.add_column("详情", width=34, no_wrap=True)
    for r in results:
        price_str = f"{r.price:.2f}" if r.price is not None else "-"
        sig_str = " ".join(_SIGNAL_LABELS.get(s, s) for s in r.signals)
        detail_parts: list[str] = []
        if "dif" in r.detail:
            detail_parts.append(f"DIF={float(r.detail['dif']):.4f}")
        if "ma5" in r.detail and "ma20" in r.detail:
            detail_parts.append(
                f"MA5={float(r.detail.get('ma5', 0)):.2f} "
                f"MA10={float(r.detail.get('ma10', 0)):.2f} "
                f"MA20={float(r.detail.get('ma20', 0)):.2f}"
            )
        detail_str = " ".join(detail_parts) if detail_parts else "-"
        table.add_row(r.ticker, r.name[:10] or "-", price_str, sig_str, detail_str[:48])
    return table


def _build_feishu_card(results: list[IntradayResult], mode: str) -> str:
    """生成飞书文本卡片。"""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    sig_names = _MODE_TO_SIGNALS.get(mode, _MODE_TO_SIGNALS["all"])
    labels = [_SIGNAL_LABELS.get(s, s) for s in sig_names]
    header = f"⚡️ 盘中扫描 {ts}\n模式：{'/'.join(labels)}\n命中 {len(results)} 只"
    lines = [header, ""]
    for r in results:
        price = f"{r.price:.2f}" if r.price is not None else "?"
        sigs = " ".join(_SIGNAL_LABELS.get(s, s) for s in r.signals)
        lines.append(f"  {r.ticker} {r.name}  ¥{price}  {sigs}")
    lines.append("")
    return "\n".join(lines)


def _save_json(results: list[IntradayResult], mode: str) -> Path:
    """保存结果到 JSON。"""
    from trade_krono_cli.config import get_settings  # noqa: PLC0415

    results_dir = Path(get_settings().results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    out = results_dir / f"intraday_scan_{ts}.json"
    payload: dict[str, Any] = {
        "timestamp": datetime.now().isoformat(),
        "mode": mode,
        "hits": len(results),
        "results": [
            {
                "ticker": r.ticker,
                "name": r.name,
                "is_etf": r.is_etf,
                "price": r.price,
                "signals": r.signals,
                "detail": r.detail,
            }
            for r in results
        ],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
