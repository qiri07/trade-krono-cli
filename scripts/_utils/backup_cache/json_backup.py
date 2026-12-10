"""scripts._utils.backup_cache.json_backup — JSON 文件备份。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path


class BackupError(Exception):
    """备份过程失败（源文件非法、快照校验不通过等）。"""


def _backup_json(src: Path, dst: Path) -> None:
    """备份 JSON 文件，写入前校验源文件是合法 JSON。

    Args:
        src: 源文件。
        dst: 目标备份路径。

    Raises:
        BackupError: 源文件不是合法 JSON（例如正在被其它进程覆盖写）。
        OSError: 读取或拷贝失败。
    """
    try:
        json.loads(src.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        msg = f"源文件不是合法 JSON，拒绝备份: {exc}"
        raise BackupError(msg) from exc

    tmp = dst.with_name(f"{dst.name}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


__all__ = [
    "BackupError",
    "_backup_json",
]
