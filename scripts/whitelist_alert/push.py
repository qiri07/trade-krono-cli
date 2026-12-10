from __future__ import annotations

from loguru import logger

from scripts.feishu_utils import push_feishu

from .models import StockAlert
from .state import _now_str


def push_alerts(results: dict[str, StockAlert]) -> bool:
    """通过飞书 text 模式推送告警报告。

    仅在存在异常时推送；无飞书 Webhook 配置时返回 False 并仅记录日志。
    """
    alert_stocks = {t: r for t, r in results.items() if r.has_alert}
    if not alert_stocks:
        logger.info("✅ 无异常，跳过飞书告警推送")
        return True

    content_lines: list[str] = [f"🚨 白名单异常告警 — {_now_str()}"]
    for ticker in sorted(alert_stocks):
        r = alert_stocks[ticker]
        change_tag = f" [{r.change}]" if r.change else ""
        content_lines.append(
            f"• {ticker} {r.name}{change_tag}: " + " | ".join(r.alerts)
        )
    content_lines.append("")
    content_lines.append(f"共 {len(alert_stocks)} 只异常，详见运行日志。")

    content = "\n".join(content_lines)
    ok = push_feishu(
        "text",
        content=content,
        title="白名单异常告警",
    )
    return ok
