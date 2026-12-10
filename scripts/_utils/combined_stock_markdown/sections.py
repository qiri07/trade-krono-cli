"""combined_stock_markdown 各章节渲染。"""

from __future__ import annotations

from typing import Any

from .constants import (
    CLUSTER_LABELS,
    INDICATOR_LABELS,
    RISK_LABELS,
    RISK_ORDER,
    STATE_ADVICE,
    STATE_LABELS,
)
from .radar import render_cluster_radar
from .utils import _active_clusters, _cluster_scores, _fmt, _score_bar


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
