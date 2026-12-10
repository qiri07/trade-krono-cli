"""飞书推送小工具。"""

from __future__ import annotations

from datetime import datetime

from .constants import _CST


def _now_cn() -> str:
    """返回北京时间字符串。"""
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S")
