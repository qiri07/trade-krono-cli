#!/usr/bin/env python3
"""scripts/backup_cache.py — 核心数据备份脚本（CLI 入口）。

在数据写入前自动备份 pipeline_cache.db 与 metadata.json。

设计要点：
  · SQLite 走官方在线备份 API（一致性快照）+ 原子 rename 落地。直接 copy2 一个正在
    写入的 WAL 库，可能得到「缺最近事务」或「页面撕裂」的损坏副本。
  · 备份文件名固定为 `<stem>_YYYYMMDD_HHMMSS.<ext>`；清理时只删这一命名格式，
    人工命名的历史快照（如 `pipeline_cache_pre1500clean_*.db`）永不被自动删除。
  · 每个文件族（pipeline_cache / metadata）独立保留 keep 份，互不挤占名额。
  · 源文件自上次备份后未变化时跳过拷贝，避免每日流程反复复制 ~1.1 GB 大库。

核心逻辑已拆分至 scripts/_utils/backup_cache/ 包；本文件仅保留
get_cache_dir / backup_all / check_status / main 与 argparse CLI，保持
`uv run python scripts/backup_cache.py` 的调用方式不变，以及测试对
`scripts.backup_cache.*` 的 monkeypatch 契约不变。

用法：
  uv run python scripts/backup_cache.py                 # 备份全部核心数据
  uv run python scripts/backup_cache.py --keep 5        # 每类保留 5 份（默认 10）
  uv run python scripts/backup_cache.py --force         # 忽略「未变化」判断，强制备份
  uv run python scripts/backup_cache.py --check-only    # 只查看备份状态，不备份
  uv run python scripts/backup_cache.py --check-only --verify  # 额外校验最新备份完整性
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import get_sqlite_conn  # noqa: E402
from scripts._utils.backup_cache import (  # noqa: E402, F401  (重导出，供测试访问 backup_cache._BACKUP_NAME_RE)
    _BACKUP_NAME_RE,
    _FAMILIES,
    DEFAULT_KEEP,
    TIMESTAMP_FMT,
    _latest_backup,
    backup_file,
    list_backups,
    prune_backups,
)


def get_cache_dir() -> Path:
    """返回缓存目录（兼容测试隔离：优先读 Settings.cache_dir）。

    Returns:
        缓存目录，读取 Settings 失败时回退到 `outputs/cache`。
    """
    try:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        return Path(get_settings().cache_dir)
    except (ImportError, OSError, RuntimeError, ValueError):
        return Path("outputs/cache")


def get_backup_dir() -> Path:
    """返回备份目录（`<cache_dir>/backups`）。"""
    return get_cache_dir() / "backups"


def _cleanup_orphan_tmp_files(backup_dir: Path) -> int:
    """清理备份目录中孤儿 .tmp 文件（由前次备份中断残留）。

    删除形如 <stem>_YYYYMMDD_HHMMSS[.ffffff].<ext>.tmp
    以及同名 .tmp-journal 文件，这些文件不应出现在正常备份中。

    只保留文件名匹配 <stem>_YYYYMMDD_HHMMSS[_ffffff].(db|json) 格式的备份，
    删除所有 .tmp / .tmp-journal 孤儿文件。

    Returns:
        删除的文件计数。
    """
    import re

    deleted = 0
    if not backup_dir.exists():
        return deleted
    # 只处理 pipeline_cache 和 metadata 两类文件
    for stem in ("pipeline_cache", "metadata"):
        # 匹配: <stem>_YYYYMMDD_HHMMSS[_ffffff].(db|json) 以及它们的 .tmp / .tmp-journal
        pattern = re.compile(
            rf"^{stem}_(\d{{8}})_(\d{{6}})(_\d{{6}})?\.(db|json)(\.tmp|\.tmp-journal)?$"
        )
        for f in backup_dir.iterdir():
            if f.is_file() and pattern.match(f.name):
                try:
                    f.unlink()
                    # 同时删除关联的 .tmp-journal 文件（如果基文件已被删除但 journal 仍存）
                    journal = f.parent / f"{f.stem}.tmp-journal"
                    if journal.exists():
                        journal.unlink()
                        deleted += 1
                except OSError:
                    pass
    return deleted


def backup_all(
    keep: int = DEFAULT_KEEP,
    *,
    force: bool = False,
    skip_if_unchanged: bool = True,
) -> dict[str, Path | None]:
    """备份全部核心数据文件并清理旧备份。

    Args:
        keep: 每个文件族保留的最近备份数量（0 表示不清理）。
        force: 为 True 时忽略「源文件未变化」判断。
        skip_if_unchanged: 为 True 时跳过未变化的源文件。

    Returns:
        备份结果字典 {源文件名: 备份路径或 None}。
    """
    cache_dir = get_cache_dir()
    backup_dir = cache_dir / "backups"

    # 首先清理孤儿 .tmp 文件（前次备份中断残留）
    deleted = _cleanup_orphan_tmp_files(backup_dir)
    if deleted:
        logger.info(f"🧹 清理了 {deleted} 个孤儿 .tmp 备份文件")

    logger.info(f"📦 开始备份数据文件（目标目录: {backup_dir}）")
    results: dict[str, Path | None] = {}
    for filename in _FAMILIES.values():
        src = cache_dir / filename
        results[filename] = backup_file(
            src,
            backup_dir,
            force=force,
            skip_if_unchanged=skip_if_unchanged,
        )

    prune_backups(backup_dir, keep)

    success = sum(1 for path in results.values() if path is not None)
    logger.info(f"✅ 备份完成: {success}/{len(results)} 个文件")
    return results


def check_status(*, verify: bool = False) -> int:
    """打印源文件与备份状态，不执行备份。

    Args:
        verify: 为 True 时对最新的 pipeline_cache 备份做 `PRAGMA integrity_check`。

    Returns:
        0 表示源文件齐全，1 表示存在缺失的核心数据文件。
    """
    cache_dir = get_cache_dir()
    backup_dir = cache_dir / "backups"
    missing = 0

    logger.info("📊 数据备份状态检查")
    logger.info("=" * 60)
    for filename in _FAMILIES.values():
        src = cache_dir / filename
        if src.exists():
            size_mb = src.stat().st_size / 1024 / 1024
            mtime = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            logger.info(f"  📁 {filename}: {size_mb:.1f} MB (最后修改: {mtime})")
        else:
            missing += 1
            logger.info(f"  ❌ {filename}: 文件不存在")

    logger.info("")
    entries: list[Path] = []
    for stem in _FAMILIES:
        entries.extend(list_backups(backup_dir, stem))
    entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    if entries:
        logger.info(f"📦 备份文件（共 {len(entries)} 个）：")
        for path in entries[:20]:
            size_mb = path.stat().st_size / 1024 / 1024
            logger.info(f"  {path.name}: {size_mb:.1f} MB")
        if len(entries) > 20:
            logger.info(f"  ... 还有 {len(entries) - 20} 个备份文件")
    else:
        logger.info("  📦 无备份文件")

    if verify:
        latest_db = _latest_backup(backup_dir, "pipeline_cache")
        if latest_db is None:
            logger.info("  ⚠️  无 DB 备份可校验")
        else:
            logger.info("")
            logger.info(f"🔍 校验最新备份: {latest_db.name}")
            try:
                conn = get_sqlite_conn(latest_db, readonly=True)
                try:
                    row = conn.execute("PRAGMA integrity_check").fetchone()
                finally:
                    conn.close()
                if row and row[0] == "ok":
                    logger.info("  ✅ integrity_check: ok")
                else:
                    missing += 1
                    logger.info(f"  ❌ integrity_check: {row}")
            except sqlite3.Error as exc:
                missing += 1
                logger.info(f"  ❌ integrity_check 执行失败: {exc}")

    return 0 if missing == 0 else 1


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 命令行参数（默认取 sys.argv[1:]）。

    Returns:
        0 表示全部成功，1 表示存在失败。
    """
    parser = argparse.ArgumentParser(description="核心数据备份脚本")
    parser.add_argument(
        "--keep",
        type=int,
        default=DEFAULT_KEEP,
        help=f"每个文件族保留的备份数量（默认 {DEFAULT_KEEP}，0 表示不限制）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略「源文件未变化」判断，强制生成新快照",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="只检查备份状态，不执行备份",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="配合 --check-only：校验最新 DB 备份的完整性",
    )
    args = parser.parse_args(argv)

    if args.check_only:
        return check_status(verify=args.verify)

    results = backup_all(args.keep, force=args.force)
    cache_dir = get_cache_dir()
    # 源文件不存在不算失败（首次运行尚无 DB），只有「文件在但备份失败」才返回非 0
    failed = [
        name for name, path in results.items() if path is None and (cache_dir / name).exists()
    ]
    if failed:
        logger.error(f"❌ 备份失败 {len(failed)} 个文件: {failed}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
