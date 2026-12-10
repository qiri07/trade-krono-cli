"""scripts._utils.launch_signal_scan.push — 飞书推送。"""

from __future__ import annotations

from typing import cast

from loguru import logger

from scripts.feishu_utils import push_feishu


def _push_feishu(
    *,
    date_str: str,
    signals: list[dict[str, object]],
    total: int,
    per_stock_push: bool,
    per_stock_limit: int,
    group_results: list[dict[str, object]] | None = None,
) -> None:
    """通过飞书推送启动信号汇总。

    group_results 为非 None 时（grid 模式），会在汇总中列出各参数组的命中数。
    """
    title = f"📈 大行情启动信号扫描 — {date_str}"
    lines = [
        f"扫描范围：{total} 只（已剔除 ST/北交所/港股/ETF）",
        f"触发信号：{len(signals)} 只",
    ]
    if group_results:
        lines.append("各参数组命中数：")
        for g in group_results:
            lines.append(
                f"  [{g['group']}] {g['signal_count']} 只 "
                f"(min_score={g['min_score']:.0f})"
            )
    lines.append("")
    if signals:
        lines.append("🔥 信号股票（按得分降序，前 10 只）：")
        for e in signals[:10]:
            reasons = cast("list[object]", e.get("reasons", []))
            lines.append(
                f"  • {e.get('code', '')} {e.get('name', '')} — "
                f"得分 {e.get('score', 0)}：{', '.join(str(r) for r in reasons[:3])}"
            )
    else:
        lines.append("今日无触发信号股票。")

    content = "\n".join(lines)
    try:
        push_feishu(mode="text", content=content, title=title)
        logger.info("✅ 飞书汇总卡片已推送")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"❌ 飞书推送失败：{exc}")

    if per_stock_push:
        limit = per_stock_limit if per_stock_limit and per_stock_limit > 0 else len(signals)
        for e in signals[:limit]:
            code6 = str(e.get("code", ""))
            name = str(e.get("name", ""))
            score = float(cast("float", e.get("score", 0.0)))
            kill_raw = e.get("kill_switch", [])
            # dict[str, object].get 在类型层返回 object，运行时实际为 list[str]
            kill: list[str] = cast("list[str]", kill_raw)  # type: ignore[assignment]  # 运行时值实际为 list[str]
            reasons_text = "；".join(
                str(r) for r in cast("list[object]", e.get("reasons", []))[:4]
            )
            ks_text = f" | ⚠️ 证伪：{', '.join(kill)}" if kill else ""
            per_content = (
                f"📊 {code6} {name}\n"
                f"启动信号得分：{score:.1f}\n"
                f"理由：{reasons_text}\n"
                f"日期：{date_str}{ks_text}"
            )
            try:
                push_feishu(mode="text", content=per_content, title=f"启动信号 {code6}")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"❌ {code6} 逐只推送失败：{exc}")
