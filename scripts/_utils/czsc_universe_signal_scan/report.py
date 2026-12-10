"""scripts._utils.czsc_universe_signal_scan.report — 命中详情读取与飞书内容构建。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .constants import OUT_DIR


def _read_hit_details(csv_path: Path) -> list[dict]:
    """读取命中股票详情（symbol / name / dt / close / signals / matched_signals）。"""
    if not csv_path.exists():
        return []
    rows: list[dict] = []
    with open(csv_path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(
                {
                    "symbol": row.get("symbol", ""),
                    "name": row.get("name", ""),
                    "dt": row.get("dt", ""),
                    "close": row.get("close", ""),
                    "signals": row.get("signals", ""),
                    "matched_signals": row.get("matched_signals", ""),
                }
            )
    return rows


def _format_matched_signals(raw: object, limit: int = 3) -> str:
    """把 CSV 中的 matched_signals（JSON 字符串或列表）格式化为简洁的信号名。

    过滤掉「跌停」等否定信号（它们只表示排除条件，并不是入选理由）。

    Args:
        raw: 原始 matched_signals 值（JSON 字符串 / list / 空值）。
        limit: 最多展示的信号条数，默认 3。

    Returns:
        以 ", " 连接的信号名，解析失败时返回空字符串。
    """
    items: list[str]
    if isinstance(raw, list):
        items = [str(s) for s in raw]
    else:
        try:
            items = [str(s) for s in json.loads(str(raw))]
        except (json.JSONDecodeError, TypeError):
            items = [s.strip().strip('"[]') for s in str(raw).split(",") if s.strip()]
    positive = [s for s in items if s and "跌停" not in s]
    return ", ".join(positive[:limit])


def _build_czsc_feishu_content(date_str: str, r1: dict, r2: dict) -> str:
    """构建飞书推送文本内容（两个预设分开展示，各含命中股票+日期+收盘价+信号键值）。

    这是「缠论信号选股」独立于综合交集汇总的第 2 个筛选结果。
    """
    lines: list[str] = []
    lines.append(f"📊 **{date_str} 缠论信号全市场选股**")
    lines.append("")

    # 预设 A: bi_ma
    lines.append("🔹 **预设 A：笔向上 + 均线多头 (bi_ma)**")
    lines.append(f"  命中：{r1['hits']}/{r1['universe']} 只，耗时 {r1['seconds']}s")
    details = _read_hit_details(Path(r1.get("output_csv", "")))
    if details:
        lines.append("  命中股票（前 10 只，格式：代码 名称 日期 收盘 信号键值）：")
        for d in details[:10]:
            sig_keys = _format_matched_signals(d.get("matched_signals", ""))
            name = d.get("name", "")
            lines.append(f"    - {d['symbol']} {name} {d['dt']} 收盘 {d['close']} {sig_keys}")
        if len(details) > 10:
            lines.append(f"    ... 共 {len(details)} 只")
    lines.append("")

    # 预设 B: third_buy
    lines.append("🔹 **预设 B：三买 + 笔向上 (third_buy)**")
    lines.append(f"  命中：{r2['hits']}/{r2['universe']} 只，耗时 {r2['seconds']}s")
    details = _read_hit_details(Path(r2.get("output_csv", "")))
    if details:
        lines.append("  命中股票（前 10 只，格式：代码 名称 日期 收盘 信号键值）：")
        for d in details[:10]:
            sig_keys = _format_matched_signals(d.get("matched_signals", ""))
            name = d.get("name", "")
            lines.append(f"    - {d['symbol']} {name} {d['dt']} 收盘 {d['close']} {sig_keys}")
        if len(details) > 10:
            lines.append(f"    ... 共 {len(details)} 只")
    lines.append("")

    total = r1["hits"] + r2["hits"]
    lines.append(f"📈 合计命中：{total} 只（两预设，未去重）")
    lines.append(f"📁 详细结果：{OUT_DIR}/")
    lines.append("")
    lines.append("※ 这是「缠论信号选股」独立于「综合交集汇总」的第 2 个筛选结果。")
    return "\n".join(lines)
