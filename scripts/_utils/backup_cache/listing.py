"""scripts._utils.backup_cache.listing — 备份文件列表与最新备份定位。"""

from __future__ import annotations

from pathlib import Path

from .constants import _BACKUP_NAME_RE


def list_backups(backup_dir: Path, stem: str) -> list[Path]:
    """按文件名时间戳倒序列出某文件族的备份。

    使用文件名时间戳而非 mtime 排序：`copy2` 会保留源文件 mtime，mtime 不能
    代表备份创建时间。

    Args:
        backup_dir: 备份目录。
        stem: 文件族前缀（如 `pipeline_cache`）。

    Returns:
        该文件族的备份路径列表，最新的在前。
    """
    if not backup_dir.exists():
        return []
    items: list[tuple[str, Path]] = []
    for path in backup_dir.glob(f"{stem}_*"):
        if not path.is_file():
            continue
        match = _BACKUP_NAME_RE.match(path.name)
        if match is not None and match.group("stem") == stem:
            items.append((match.group("ts"), path))
    items.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in items]


def _latest_backup(backup_dir: Path, stem: str) -> Path | None:
    """返回某文件族最新的备份，没有则返回 None。"""
    backups = list_backups(backup_dir, stem)
    return backups[0] if backups else None


__all__ = [
    "list_backups",
    "_latest_backup",
]
