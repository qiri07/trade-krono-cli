"""scripts/feishu_utils.py — 飞书推送唯一库实现层（兼容 shim）。

提供配置管理、卡片构建、WebSocket 发送、统一发送分发；
所有上层调用（feishu_cli、各选股/分析脚本）均应仅依赖本模块。

纯逻辑已拆分至 scripts/_utils/feishu_utils/ 包（constants / utils / cards /
config / push / webhook / notify）。本文件仅保留模块级名称绑定，以保持
`from scripts.feishu_utils import ...` 与 `patch.object(scripts.feishu_utils,
"name", ...)` 的 monkeypatch 契约不变。
"""

from __future__ import annotations

from scripts._utils.feishu_utils import (  # noqa: F401
    _CST,
    _DEFAULT_CONFIG,
    _FEISHU_CLI,
    _now_cn,
    _status_emoji,
    _template,
    build_buffett_card,
    build_ci_card,
    build_daily_card,
    build_text_card,
    get_webhook_url,
    load_config,
    push_feishu,
    send_feishu,
    send_notification,
)

__all__ = [
    "_CST",
    "_DEFAULT_CONFIG",
    "_FEISHU_CLI",
    "_now_cn",
    "_status_emoji",
    "_template",
    "build_buffett_card",
    "build_ci_card",
    "build_daily_card",
    "build_text_card",
    "get_webhook_url",
    "load_config",
    "push_feishu",
    "send_feishu",
    "send_notification",
]
