"""scripts._utils.backup_cache.constants — 备份常量与命名规则。"""

from __future__ import annotations

import re

DEFAULT_KEEP = 10
TIMESTAMP_FMT = "%Y%m%d_%H%M%S"

# 仅匹配本脚本生成的备份名：<stem>_YYYYMMDD_HHMMSS[_ffffff].<ext>
_BACKUP_NAME_RE = re.compile(r"^(?P<stem>.+)_(?P<ts>\d{8}_\d{6}(?:_\d{6})?)\.(?P<suffix>db|json)$")

# 文件族：备份名前缀 → 源文件名
_FAMILIES: dict[str, str] = {
    "pipeline_cache": "pipeline_cache.db",
    "metadata": "metadata.json",
}

__all__ = [
    "DEFAULT_KEEP",
    "TIMESTAMP_FMT",
    "_BACKUP_NAME_RE",
    "_FAMILIES",
]
