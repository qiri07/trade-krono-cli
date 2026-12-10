"""飞书推送常量与路径。"""

from __future__ import annotations

from datetime import timedelta, timezone
from pathlib import Path

_CST = timezone(timedelta(hours=8))
_FEISHU_CLI = Path(__file__).resolve().parent.parent.parent / "feishu_cli.py"
_DEFAULT_CONFIG = Path("~/.config/feishu-notify/config.json").expanduser()
