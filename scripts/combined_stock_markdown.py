#!/usr/bin/env python3
"""综合选股 Markdown 报告生成器。

把 ``combined_intersection_YYYYMMDD.json`` 的汇总结果渲染成人类可读的
Markdown 报告，包含：

  1. 市场状态解读（状态、置信度、6 项指标、当前因子簇权重）
  2. 因子簇雷达图（ASCII 雷达 + 数值条形图）
  3. 候选明细表（共振分、簇数、命中线、技术面、风控等级、回测摘要）
  4. 风控提示（分级统计 + 逐条风险告警）
  5. 回测汇总（覆盖率、平均收益、胜率、最大回撤）

用法：
    uv run python scripts/combined_stock_markdown.py --date 2026-11-27
    uv run python scripts/combined_stock_markdown.py --json <path> --out <dir>
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import is_post_close_trading_window

# ─────────────────────────────────────────────────────────────────────────────
# 常量与文案
# ─────────────────────────────────────────────────────────────────────────────

CLUSTER_LABELS: dict[str, str] = {
    "value_quality": "价值/质量",
    "trend_momentum": "趋势动量",
    "structure": "结构形态",
    "capital_flow": "资金筹码",
}

STATE_LABELS: dict[str, str] = {
    "BULL": "牛市",
    "BEAR": "熊市",
    "SIDEWAYS": "震荡市",
}

STATE_ADVICE: dict[str, str] = {
    "BULL": "牛市环境：趋势动量与资金筹码权重上调，可适度提高仓位、放宽止盈。",
    "BEAR": "熊市环境：价值质量与结构形态权重上调，建议降低仓位、收紧止损、回避追高。",
    "SIDEWAYS": "震荡市环境：四簇权重趋于均衡，建议控制单票仓位、严格执行区间止盈止损。",
}

INDICATOR_LABELS: dict[str, str] = {
    "ma_trend": "均线趋势",
    "ma_slope": "均线斜率",
    "breadth": "市场宽度",
    "volume_trend": "量能趋势",
    "volatility": "波动率",
    "momentum": "动量强度",
}

RISK_LABELS: dict[str, str] = {
    "low": "🟢 低",
    "medium": "🟡 中",
    "high": "🟠 高",
    "extreme": "🔴 极高",
}

RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2, "extreme": 3}


# ─────────────────────────────────────────────────────────────────────────────
# 小工具
# ─────────────────────────────────────────────────────────────────────────────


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


def _draw_line(
    grid: list[list[str]],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    ch: str = "*",
) -> None:
    """在字符网格上画一条直线（Bresenham），用于雷达图多边形边。"""
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
            if grid[y][x] in (" ", "·"):
                grid[y][x] = ch
        if x == x1 and y == y1:
            break
        err2 = 2 * err
        if err2 > -dy:
            err += -dy
            x += sx
        if err2 < dx:
            err += dx
            y += sy


def render_cluster_radar(
    scores: dict[str, float],
    size: int = 13,
) -> list[str]:
    """渲染 4 轴 ASCII 雷达图（上=价值/质量，右=趋势动量，下=结构形态，左=资金筹码）。

    Args:
        scores: 因子簇 -> 0-1 得分。
        size: 画布边长（奇数，默认 13）。

    Returns:
        逐行字符串列表，可直接写入 Markdown 代码块。
    """
    size = max(7, size | 1)  # 保证奇数，便于定位中心
    center = size // 2
    radius = center
    grid = [[" " for _ in range(size)] for _ in range(size)]

    # 四条轴线（上/右/下/左）
    for i in range(1, radius + 1):
        grid[center - i][center] = "·"
        grid[center + i][center] = "·"
        grid[center][center - i] = "·"
        grid[center][center + i] = "·"
    grid[center][center] = "+"

    axes = [
        ("value_quality", -1, 0),  # 上
        ("trend_momentum", 0, 1),  # 右
        ("structure", 1, 0),  # 下
        ("capital_flow", 0, -1),  # 左
    ]
    points: list[tuple[int, int]] = []
    for key, dy, dx in axes:
        score = max(0.0, min(1.0, scores.get(key, 0.0)))
        dist = max(1, int(round(score * radius)))
        points.append((center + dx * dist, center + dy * dist))

    # 连接 4 个顶点，形成蛛网多边形
    for idx in range(len(points)):
        x0, y0 = points[idx]
        x1, y1 = points[(idx + 1) % len(points)]
        _draw_line(grid, x0, y0, x1, y1)

    for x, y in points:
        grid[y][x] = "●"

    return ["".join(row).rstrip() for row in grid]


# ─────────────────────────────────────────────────────────────────────────────
# 各章节渲染
# ─────────────────────────────────────────────────────────────────────────────


def render_market_state(payload: dict[str, Any]) -> list[str]:
    """渲染「市场状态解读」章节。"""
    ms = payload.get("market_state") or {}
    state = str(ms.get("state") or "UNKNOWN")
    label = STATE_LABELS.get(state, state)
    details = ms.get("details") or {}

    lines = [
        "## 一、市场状态解读",
        "",
        f"- **状态**：`{state}`（{label}）",
        f"- **置信度**：{_fmt(ms.get('confidence'), 2)}",
        f"- **综合得分**：{_fmt(ms.get('score'), 4)}",
        f"- **指数标的**：`{ms.get('index_symbol') or '—'}`",
        f"- **解读**：{STATE_ADVICE.get(state, '未识别的市场状态，建议按震荡市处理。')}",
        "",
    ]

    indicators = [k for k in INDICATOR_LABELS if k in details]
    if indicators:
        lines += ["| 指标 | 评分 | 图示 |", "| --- | ---: | --- |"]
        for key in indicators:
            value = details.get(key)
            numeric = float(value) if isinstance(value, (int, float)) else 0.0
            lines.append(
                f"| {INDICATOR_LABELS[key]} | {_fmt(value, 2)} | "
                f"`{_score_bar((numeric + 1) / 2)}` |"
            )
        lines.append("")

    weights = payload.get("cluster_weights") or {}
    if weights:
        lines += ["### 当前因子簇权重", "", "| 因子簇 | 权重 |", "| --- | ---: |"]
        for key, weight in weights.items():
            lines.append(f"| {CLUSTER_LABELS.get(key, key)} | {_fmt(float(weight) * 100, 0, '%')} |")
        lines.append("")

    return lines


def render_factor_radar(payload: dict[str, Any], top_n: int = 5) -> list[str]:
    """渲染「因子簇雷达图」章节（Top N 候选）。"""
    analyzed = payload.get("analyzed") or []
    lines = [
        f"## 二、因子簇雷达图（Top {min(top_n, len(analyzed) or 0)}）",
        "",
    ]
    if not analyzed:
        lines += ["_当日无候选，跳过雷达图。_", ""]
        return lines

    for entry in analyzed[:top_n]:
        scores = _cluster_scores(entry)
        active = _active_clusters(entry)
        radar = render_cluster_radar(scores)
        code = entry.get("code", "")
        name = entry.get("name") or ""
        resonance = entry.get("resonance") or {}
        lines += [
            f"### {code} {name}".rstrip(),
            "",
            f"- 共振综合分：**{_fmt(resonance.get('final_score'), 4)}**"
            f"（加权 {_fmt(resonance.get('total_weighted_score'), 4)}"
            f" + 跨簇加成 {_fmt(resonance.get('cross_cluster_bonus'), 2)}）",
            f"- 命中因子簇（{len(active)}）：{'、'.join(active) if active else '—'}",
            "",
            "```text",
            "上=价值/质量  右=趋势动量  下=结构形态  左=资金筹码",
            *radar,
            "```",
            "",
            "| 因子簇 | 原始得分 | 图示 |",
            "| --- | ---: | --- |",
        ]
        for key, label in CLUSTER_LABELS.items():
            lines.append(f"| {label} | {_fmt(scores[key], 3)} | `{_score_bar(scores[key])}` |")
        lines.append("")

    return lines


def render_candidates_table(payload: dict[str, Any]) -> list[str]:
    """渲染「候选明细表」章节。"""
    analyzed = payload.get("analyzed") or []
    lines = [
        "## 三、候选明细",
        "",
        f"共 **{len(analyzed)}** 只候选通过共振 / 交集 / 硬过滤。",
        "",
    ]
    if not analyzed:
        lines += ["_当日无候选。_", ""]
        return lines

    lines += [
        "| # | 代码 | 名称 | 共振分 | 簇数 | 命中线 | 技术分 | 收盘 | 风控 | 回测收益 | 交易数 |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for idx, entry in enumerate(analyzed, start=1):
        resonance = entry.get("resonance") or {}
        backtest = entry.get("backtest") or {}
        risk = str(entry.get("risk_level") or "")
        lines.append(
            "| {idx} | `{code}` | {name} | {score} | {clusters} | {hits} | {tech} | "
            "{close} | {risk} | {ret} | {trades} |".format(
                idx=idx,
                code=entry.get("code", ""),
                name=entry.get("name") or "—",
                score=_fmt(resonance.get("final_score"), 4),
                clusters=len(_active_clusters(entry)),
                hits=entry.get("hit_count", "—"),
                tech=_fmt(entry.get("score"), 1),
                close=_fmt(entry.get("close")),
                risk=RISK_LABELS.get(risk, risk or "—"),
                ret=_fmt(backtest.get("total_return_pct"), 2, "%"),
                trades=_fmt(backtest.get("n_trades"), 0),
            )
        )
    lines.append("")
    return lines


def render_risk_section(payload: dict[str, Any]) -> list[str]:
    """渲染「风控提示」章节。"""
    analyzed = payload.get("analyzed") or []
    lines = ["## 四、风控提示", ""]

    if not analyzed:
        lines += ["_当日无候选，无风控提示。_", ""]
        return lines

    counts: dict[str, int] = {}
    alert_entries: list[tuple[str, str, list[Any]]] = []
    for entry in analyzed:
        level = str(entry.get("risk_level") or "unknown")
        counts[level] = counts.get(level, 0) + 1
        alerts = entry.get("risk_alerts") or []
        if alerts:
            alert_entries.append(
                (str(entry.get("code") or ""), str(entry.get("name") or ""), list(alerts))
            )

    lines += ["### 风险等级分布", "", "| 风险等级 | 数量 |", "| --- | ---: |"]
    for level in sorted(counts, key=lambda x: RISK_ORDER.get(x, 99)):
        lines.append(f"| {RISK_LABELS.get(level, level)} | {counts[level]} |")
    lines.append("")

    high_risk = [
        e
        for e in analyzed
        if RISK_ORDER.get(str(e.get("risk_level") or ""), -1) >= RISK_ORDER["high"]
    ]
    if high_risk:
        lines += ["### 高风险标的", ""]
        for entry in high_risk:
            lines.append(
                f"- `{entry.get('code')}` {entry.get('name') or ''}"
                f"：{RISK_LABELS.get(str(entry.get('risk_level')), '')}"
            )
        lines.append("")

    if alert_entries:
        lines += ["### 逐条风险告警", ""]
        for code, name, alerts in alert_entries:
            lines.append(f"- `{code}` {name}".rstrip())
            for alert in alerts:
                if isinstance(alert, dict):
                    level = alert.get("level") or alert.get("severity") or ""
                    message = alert.get("message") or alert.get("reason") or str(alert)
                    action = alert.get("suggestion") or alert.get("action") or ""
                    suffix = f"；建议：{action}" if action else ""
                    lines.append(f"  - [{level}] {message}{suffix}")
                else:
                    lines.append(f"  - {alert}")
        lines.append("")
    else:
        lines += ["_当日候选无显式风险告警。_", ""]

    lines += [
        "### 组合级纪律",
        "",
        "- 单票仓位不超过总资金的 20%，单行业敞口不超过 35%。",
        "- 以 ATR 或固定百分比设置止损，跌破止损位无条件离场。",
        "- 熊市/震荡市优先执行区间止盈，避免利润回吐。",
        "",
    ]
    return lines


def render_backtest_section(payload: dict[str, Any]) -> list[str]:
    """渲染「回测汇总」章节。"""
    analyzed = payload.get("analyzed") or []
    lines = ["## 五、回测汇总", ""]

    available = [
        e
        for e in analyzed
        if (e.get("backtest") or {}).get("available")
        and ((e.get("backtest") or {}).get("n_trades") or 0) > 0
    ]
    if not available:
        lines += ["_当日未启用历史回测，或回测无有效成交记录。_", ""]
        return lines

    returns = [
        float((e.get("backtest") or {}).get("total_return_pct") or 0.0) for e in available
    ]
    win_rates = [
        float((e.get("backtest") or {}).get("win_rate_pct") or 0.0) for e in available
    ]
    drawdowns = [
        float((e.get("backtest") or {}).get("max_drawdown_pct") or 0.0) for e in available
    ]
    total_trades = sum(int((e.get("backtest") or {}).get("n_trades") or 0) for e in available)

    avg_ret = sum(returns) / len(returns)
    avg_win = sum(win_rates) / len(win_rates)
    avg_dd = sum(drawdowns) / len(drawdowns)

    lines += [
        "| 指标 | 数值 |",
        "| --- | ---: |",
        f"| 有效回测标的 | {len(available)} / {len(analyzed)} |",
        f"| 累计成交笔数 | {total_trades} |",
        f"| 平均区间收益 | {avg_ret:.2f}% |",
        f"| 平均胜率 | {avg_win:.2f}% |",
        f"| 平均最大回撤 | {avg_dd:.2f}% |",
        "",
    ]

    ranked = sorted(
        available,
        key=lambda e: -float((e.get("backtest") or {}).get("total_return_pct") or 0.0),
    )
    lines += ["### 回测收益前 5", "", "| 代码 | 名称 | 区间收益 | 胜率 | 交易数 |", "| --- | --- | ---: | ---: | ---: |"]
    for entry in ranked[:5]:
        bt = entry.get("backtest") or {}
        lines.append(
            f"| `{entry.get('code')}` | {entry.get('name') or '—'} | "
            f"{_fmt(bt.get('total_return_pct'), 2, '%')} | "
            f"{_fmt(bt.get('win_rate_pct'), 1, '%')} | {_fmt(bt.get('n_trades'), 0)} |"
        )
    lines.append("")

    lines += [
        "> 回测基于本地缓存的历史信号与收盘价，采用固定持仓周期、双边成本与"
        "涨跌停/T+1 约束，仅用于横向比较，不构成收益承诺。",
        "",
    ]
    return lines


# ─────────────────────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────────────────────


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


def main() -> None:
    """CLI：从已有 JSON 生成 Markdown 报告。"""
    parser = argparse.ArgumentParser(description="综合选股 Markdown 报告生成")
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD")
    parser.add_argument("--json", default=None, help="汇总 JSON 路径（优先于 --date）")
    parser.add_argument("--out", default=None, help="输出目录（默认 results_dir）")
    parser.add_argument("--top-radar", type=int, default=5, help="雷达图展示前 N 只（默认 5）")
    args = parser.parse_args()

    from trade_krono_cli.config import get_settings

    results_dir = Path(get_settings().results_dir)
    json_path = Path(args.json) if args.json else None
    if json_path is None:
        if not args.date:
            parser.error("必须提供 --date 或 --json")
        json_path = results_dir / f"combined_intersection_{args.date.replace('-', '')}.json"

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    out_path = write_markdown_report(
        payload, Path(args.out) if args.out else results_dir, top_radar=args.top_radar
    )
    logger.info(f"✅ 完成: {out_path}")


if __name__ == "__main__":
    main()
