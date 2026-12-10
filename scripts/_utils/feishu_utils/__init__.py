"""scripts._utils.feishu_utils — 飞书推送库实现层（子模块拆分）。

核心逻辑已拆分到子模块：
  - constants：_CST / _FEISHU_CLI / _DEFAULT_CONFIG
  - utils：_now_cn
  - cards：build_ci_card / build_daily_card / build_buffett_card / build_text_card / _template / _status_emoji
  - config：load_config / get_webhook_url
  - push：push_feishu
  - webhook：send_feishu
  - notify：send_notification

兼容 shim scripts/feishu_utils.py 仅保留模块级名称绑定，以保持
`from scripts.feishu_utils import ...` 与 `monkeypatch` 契约不变。
"""

from __future__ import annotations

from .cards import (  # noqa: F401
    _status_emoji,
    _template,
    build_buffett_card,
    build_ci_card,
    build_daily_card,
    build_text_card,
)
from .config import get_webhook_url, load_config  # noqa: F401
from .constants import _CST, _DEFAULT_CONFIG, _FEISHU_CLI  # noqa: F401
from .notify import send_notification  # noqa: F401
from .push import push_feishu  # noqa: F401
from .utils import _now_cn  # noqa: F401
from .webhook import send_feishu  # noqa: F401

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
