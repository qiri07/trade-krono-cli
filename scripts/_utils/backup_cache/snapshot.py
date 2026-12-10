"""scripts._utils.backup_cache.snapshot — 跳过判断与备份路径生成。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .constants import TIMESTAMP_FMT
from .fingerprint import _fingerprint_matches, _source_fingerprint
from .state import _load_state


def _should_skip(src: Path, backup_dir: Path) -> Path | None:
    """源文件自上次备份后是否未变更，可跳过本次备份。

    判据：源文件当前指纹与上次备份时记录的指纹一致。

    Args:
        src: 源文件。
        backup_dir: 备份目录。

    Returns:
        未变更时返回应沿用的最新备份路径，否则返回 None。
    """
    state = _load_state(backup_dir)
    entry = state.get(src.name)
    if not entry:
        return None
    latest = backup_dir / entry.get("backup", "")
    if not latest.exists():
        return None
    if _fingerprint_matches(_source_fingerprint(src), entry.get("fingerprint")):
        return latest
    return None


def _next_backup_path(backup_dir: Path, stem: str, suffix: str) -> Path:
    """生成不与现有文件冲突的备份路径（同秒多次备份时追加微秒）。"""
    base = datetime.now().strftime(TIMESTAMP_FMT)
    candidate = backup_dir / f"{stem}_{base}{suffix}"
    if not candidate.exists():
        return candidate
    micros = datetime.now().strftime("%f")
    return backup_dir / f"{stem}_{base}_{micros}{suffix}"


__all__ = [
    "_should_skip",
    "_next_backup_path",
]
