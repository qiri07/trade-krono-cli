"""scripts._utils.backup_cache.state — 备份状态持久化（.backup_state.json）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .fingerprint import _STATE_NAME


def _load_state(backup_dir: Path) -> dict[str, dict]:
    """加载备份状态文件，记录各源文件上次备份时的指纹。

    Args:
        backup_dir: 备份目录。

    Returns:
        状态字典 {源文件名: {"backup": 备份名, "fingerprint": 指纹, ...}}，
        读取失败返回空字典。
    """
    path = backup_dir / _STATE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(backup_dir: Path, state: dict[str, dict]) -> None:
    """原子方式写入备份状态文件。"""
    path = backup_dir / _STATE_NAME
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


__all__ = [
    "_load_state",
    "_save_state",
]
