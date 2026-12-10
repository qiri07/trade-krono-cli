"""scripts._utils.backup_cache.sqlite_backup — SQLite 一致性快照与差异备份。"""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

from scripts._utils import get_sqlite_conn

from .fingerprint import _sqlite_header


def _verify_sqlite(dst: Path) -> None:
    """对 SQLite 文件执行 PRAGMA integrity_check，失败则抛异常。

    Args:
        dst: 待校验的 SQLite 文件路径。

    Raises:
        sqlite3.Error: 完整性校验失败。
    """
    conn = sqlite3.connect(str(dst))
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    finally:
        conn.close()
    if not row or row[0] != "ok":
        msg = f"备份完整性校验失败: {row}"
        raise sqlite3.DatabaseError(msg)


def _backup_sqlite(src: Path, dst: Path) -> None:
    """用 SQLite 在线备份 API 生成一致性全量快照并校验完整性。

    Args:
        src: 源数据库路径。
        dst: 目标备份路径（调用方保证其位于目标目录，便于原子 rename）。

    Raises:
        sqlite3.Error: 备份或完整性校验失败。
    """
    tmp = dst.with_name(f"{dst.name}.tmp")
    tmp.unlink(missing_ok=True)
    # 源连接以只读方式打开：在线备份只需读取源，且只读连接不会向源执行
    # PRAGMA journal_mode=WAL，避免把源数据库切为 WAL 导致其文件头变更
    # 计数器滞后，进而让「未变更则跳过」的判断失效。
    src_conn = get_sqlite_conn(src, readonly=True)
    try:
        dst_conn = sqlite3.connect(str(tmp))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
        _verify_sqlite(tmp)
        os.replace(tmp, dst)
    finally:
        src_conn.close()
        tmp.unlink(missing_ok=True)


def _backup_differential(src: Path, base: Path, dst: Path) -> None:
    """以已有备份为基数，仅将与源文件不同的页写入新备份（差异备份）。

    逐页对比基数与源文件，不同页从源文件复制，相同页保留基数内容，避免
    重复写入未变更页面；最后按源文件长度裁剪或扩展，再做完整性校验并
    原子替换目标。结果与源文件逐字节一致。

    Args:
        src: 源数据库路径。
        base: 上一次备份文件，作为差异基数。
        dst: 目标备份路径。

    Raises:
        OSError: 页大小不一致或文件头不可读，无法做差异备份。
        sqlite3.Error: 完整性校验失败。
    """
    src_info = _sqlite_header(src)
    base_info = _sqlite_header(base)
    if src_info is None or base_info is None:
        msg = "无法读取 SQLite 文件头，无法做差异备份"
        raise OSError(msg)
    src_page_size, _, src_size = src_info
    base_page_size, _, base_size = base_info
    if src_page_size != base_page_size:
        msg = f"页大小不一致（源 {src_page_size}，基数 {base_page_size}），无法做差异备份"
        raise OSError(msg)

    tmp = dst.with_name(f"{dst.name}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        shutil.copyfile(base, tmp)
        with src.open("rb") as fs, tmp.open("r+b") as fd:
            common = min(src_size, base_size)
            for off in range(0, common, src_page_size):
                fs.seek(off)
                src_page = fs.read(src_page_size)
                fd.seek(off)
                if fd.read(src_page_size) != src_page:
                    fd.seek(off)
                    fd.write(src_page)
            if src_size > base_size:
                fd.seek(base_size)
                fs.seek(base_size)
                remaining = src_size - base_size
                while remaining > 0:
                    chunk = fs.read(min(remaining, 1 << 20))
                    if not chunk:
                        break
                    fd.write(chunk)
                    remaining -= len(chunk)
            elif src_size < base_size:
                fd.truncate(src_size)
        _verify_sqlite(tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


__all__ = [
    "_backup_sqlite",
    "_backup_differential",
    "_verify_sqlite",
]
