"""scripts._utils.backup_cache.fingerprint — 源文件指纹与 SQLite 文件头读取。"""

from __future__ import annotations

from pathlib import Path


def _sqlite_header(path: Path) -> tuple[int, int, int] | None:
    """读取 SQLite 文件头：页大小、文件变更计数器、文件大小。

    变更计数器位于文件头偏移 24（4 字节大端），每次提交写入时递增，比 mtime 更能
    可靠地反映数据库内容是否已变更，也不会因文件系统 mtime 粒度而误判。

    Args:
        path: SQLite 文件路径。

    Returns:
        (page_size, change_counter, file_size)，读取失败返回 None。
    """
    try:
        st = path.stat()
        with path.open("rb") as f:
            header = f.read(28)
        if len(header) < 28:
            return None
        page_size = int.from_bytes(header[16:18], "big")
        if page_size == 1:
            page_size = 65536
        change_counter = int.from_bytes(header[24:28], "big")
        return page_size, change_counter, st.st_size
    except OSError:
        return None


_STATE_NAME = ".backup_state.json"


def _source_fingerprint(src: Path) -> dict | None:
    """返回源文件的指纹（用于判断是否已变更）。

    SQLite 文件用 (文件大小, 变更计数器)；其它文件用 (文件大小, mtime_ns)。
    变更计数器读自源文件本身（而非备份），因此不受在线备份写入目标文件时
    重置计数器的影响，也不会因 mtime 粒度误判。

    Args:
        src: 源文件路径。

    Returns:
        指纹字典，读取失败返回 None。
    """
    try:
        st = src.stat()
    except OSError:
        return None
    if src.suffix == ".db":
        info = _sqlite_header(src)
        if info is None:
            return None
        _, change_counter, size = info
        return {"size": size, "change_counter": change_counter}
    return {"size": st.st_size, "change_counter": None, "mtime_ns": st.st_mtime_ns}


def _fingerprint_matches(a: dict | None, b: dict | None) -> bool:
    """两个源文件指纹是否一致（表示内容未变更）。"""
    if a is None or b is None:
        return False
    if a.get("size") != b.get("size"):
        return False
    if a.get("change_counter") is not None and b.get("change_counter") is not None:
        return a["change_counter"] == b["change_counter"]
    return a.get("mtime_ns") == b.get("mtime_ns")


__all__ = [
    "_STATE_NAME",
    "_sqlite_header",
    "_source_fingerprint",
    "_fingerprint_matches",
]
