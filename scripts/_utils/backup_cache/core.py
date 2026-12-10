"""scripts._utils.backup_cache.core — 单文件备份编排与旧备份清理。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from loguru import logger

from .constants import _FAMILIES
from .fingerprint import _source_fingerprint
from .json_backup import BackupError, _backup_json
from .listing import _latest_backup, list_backups
from .snapshot import _next_backup_path, _should_skip
from .sqlite_backup import _backup_differential, _backup_sqlite
from .state import _load_state, _save_state


def backup_file(
    src: Path,
    backup_dir: Path,
    *,
    force: bool = False,
    skip_if_unchanged: bool = True,
) -> Path | None:
    """备份单个文件到备份目录。

    Args:
        src: 源文件路径。
        backup_dir: 备份目录。
        force: 为 True 时忽略「源文件未变化」判断，强制生成新快照。
        skip_if_unchanged: 为 True 时，源文件自上次备份后未变化则跳过拷贝。

    Returns:
        备份文件路径（跳过时返回已存在的最新备份）；源文件缺失或备份失败返回 None。
    """
    if not src.exists():
        logger.warning(f"⚠️  源文件不存在，跳过: {src}")
        return None

    if skip_if_unchanged and not force:
        latest = _should_skip(src, backup_dir)
        if latest is not None:
            logger.info(f"⏭️  {src.name} 自上次备份后未变化，跳过（{latest.name}）")
            return latest

    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = _next_backup_path(backup_dir, src.stem, src.suffix)

    kind = "全量"
    try:
        if src.suffix == ".db":
            previous = _latest_backup(backup_dir, src.stem)
            if previous is not None:
                try:
                    _backup_differential(src, previous, dst)
                    kind = "差异"
                except OSError:
                    # 页大小不一致或文件头不可读，退化为全量在线备份
                    _backup_sqlite(src, dst)
            else:
                _backup_sqlite(src, dst)
        else:
            _backup_json(src, dst)
    except (OSError, sqlite3.Error, BackupError) as exc:
        logger.error(f"❌ 备份失败 {src}: {exc}")
        return None

    size_mb = dst.stat().st_size / 1024 / 1024
    logger.info(f"✅ 已备份 {src.name} -> {dst.name} ({kind}, {size_mb:.1f} MB)")
    # 记录本次备份时源文件的指纹，供下一次「未变更则跳过」判断
    try:
        state = _load_state(backup_dir)
        state[src.name] = {
            "backup": dst.name,
            "fingerprint": _source_fingerprint(src),
            "backup_at": datetime.now().isoformat(),
        }
        _save_state(backup_dir, state)
    except OSError as exc:
        logger.warning(f"⚠️  记录备份状态失败: {exc}")
    return dst


def prune_backups(
    backup_dir: Path,
    keep: int,
    *,
    stems: tuple[str, ...] = tuple(_FAMILIES),
) -> list[Path]:
    """按文件族分别清理旧备份，只删本脚本生成的备份名。

    Args:
        backup_dir: 备份目录。
        keep: 每个文件族保留的最近备份数量（<=0 表示不清理）。
        stems: 需要清理的文件族前缀。

    Returns:
        被删除的备份路径列表。
    """
    if keep <= 0:
        return []

    deleted: list[Path] = []
    for stem in stems:
        for old in list_backups(backup_dir, stem)[keep:]:
            try:
                old.unlink()
            except OSError as exc:
                logger.warning(f"⚠️  清理旧备份失败 {old.name}: {exc}")
                continue
            logger.info(f"🗑️  清理旧备份 {old.name}")
            deleted.append(old)
    return deleted


__all__ = [
    "backup_file",
    "prune_backups",
]
