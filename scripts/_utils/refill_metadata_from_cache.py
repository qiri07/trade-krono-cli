"""scripts._utils.refill_metadata_from_cache — 从本地 SQLite 缓存补齐 metadata.json。

从 pipeline_cache.db 的 stock_name_cache / financial_cache 表读取
名称、PE、PB，补齐到 outputs/cache/metadata.json。不依赖任何外网接口，
完全基于本地缓存，供每日流程在网络不可用时自动补齐元数据。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import cast

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger  # noqa: E402

from scripts._utils import CACHE_DB, get_sqlite_conn  # noqa: E402
from scripts._utils.metadata import get_cache_db_path  # noqa: E402
from scripts._utils.ticker import is_a_share_stock  # noqa: E402

METADATA_FILE: Path = get_cache_db_path().parent / "metadata.json"
FINANCIAL_FIELDS: tuple[str, ...] = ("pe_ttm", "pb", "pcf_ttm", "ps_ttm", "debt_to_asset")


def _atomic_write_json(path: Path, data: dict[str, object]) -> None:
    """原子写 JSON：先写临时文件再 os.replace，避免读到半截文件。

    Args:
        path: 目标文件路径。
        data: 待写入的 JSON 映射。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_metadata() -> dict[str, dict[str, object]]:
    """加载 metadata.json，失败返回空字典。"""
    try:
        with METADATA_FILE.open(encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        logger.warning(f"⚠️  读取 metadata.json 失败: {e}，将全量重建")
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def fetch_names_from_cache(conn: sqlite3.Connection) -> dict[str, str]:
    """从 stock_name_cache 读取 A 股名称映射。

    Args:
        conn: SQLite 连接（已打开）。

    Returns:
        {ticker: name} 映射，仅包含 A 股。
    """
    rows = conn.execute(
        """
        SELECT ticker, name FROM stock_name_cache
        WHERE (ticker LIKE 'sh.6%' OR ticker LIKE 'sz.0%' OR ticker LIKE 'sz.3%')
          AND name IS NOT NULL AND name != ''
        """
    ).fetchall()
    name_map: dict[str, str] = {}
    for ticker, name in rows:
        if is_a_share_stock(ticker) and name:
            name_map[ticker] = str(name).strip()
    return name_map


def fetch_financials_from_cache(
    conn: sqlite3.Connection,
) -> dict[str, dict[str, float]]:
    """从 financial_cache 读取每只 A 股最新的财务指标。

    对同一只股票多条记录，按 date 降序取最新一条的各字段值。

    Args:
        conn: SQLite 连接（已打开）。

    Returns:
        {ticker: {field: value}} 映射，仅包含有有效值的字段。
    """
    rows = conn.execute(
        """
        SELECT ticker, data FROM financial_cache
        WHERE (ticker LIKE 'sh.6%' OR ticker LIKE 'sz.0%' OR ticker LIKE 'sz.3%')
          AND data IS NOT NULL
        """
    ).fetchall()

    # 按 ticker + field 聚合所有 (date, val)
    ticker_field_entries: dict[str, dict[str, list[tuple[str, float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for ticker, data_blob in rows:
        try:
            data = json.loads(data_blob)
            if not isinstance(data, dict):
                continue
            date = str(data.get("date", ""))
            for field in FINANCIAL_FIELDS:
                val = data.get(field)
                if val is not None and isinstance(val, (int, float)) and val > 0:
                    ticker_field_entries[ticker][field].append((date, float(val)))
        except (json.JSONDecodeError, TypeError, ValueError) as e:
            logger.debug(f"financial_cache 解析失败 {ticker}: {e}")
            continue

    # 取每个字段的最新值
    ticker_latest: dict[str, dict[str, float]] = {}
    for ticker, fields in ticker_field_entries.items():
        latest: dict[str, float] = {}
        for field, entries in fields.items():
            entries.sort(key=lambda x: x[0], reverse=True)
            latest[field] = entries[0][1]
        ticker_latest[ticker] = latest

    return ticker_latest


def refill_metadata(
    metadata: dict[str, dict[str, object]],
    names: dict[str, str],
    financials: dict[str, dict[str, float]],
) -> tuple[dict[str, dict[str, object]], dict[str, int]]:
    """将名称和财务指标补齐到 metadata 中。

    已有有效值的字段不覆盖，仅补缺失。

    Args:
        metadata: 现有 metadata.json 内容。
        names: 从 stock_name_cache 读取的名称映射。
        financials: 从 financial_cache 读取的财务指标映射。

    Returns:
        (补齐后的 metadata, 各字段补齐计数)。
    """
    stats: dict[str, int] = {
        "name_filled": 0,
        "name_already": 0,
        "pe_filled": 0,
        "pe_already": 0,
        "pb_filled": 0,
        "pb_already": 0,
    }

    for ticker, v in metadata.items():
        if not is_a_share_stock(ticker):
            continue

        # 补齐名称
        if v.get("name") and str(v.get("name")).strip():
            stats["name_already"] += 1
        elif ticker in names:
            v["name"] = names[ticker]
            stats["name_filled"] += 1

        # 补齐财务字段
        if ticker in financials:
            latest = financials[ticker]
            for src_field, dst_field in (("pe_ttm", "pe_ttm"), ("pb", "pb")):
                current = v.get(dst_field)
                if current is not None and isinstance(current, (int, float)) and current > 0:
                    if src_field == "pe_ttm":
                        stats["pe_already"] += 1
                    elif src_field == "pb":
                        stats["pb_already"] += 1
                elif src_field in latest:
                    v[dst_field] = latest[src_field]
                    if src_field == "pe_ttm":
                        stats["pe_filled"] += 1
                    elif src_field == "pb":
                        stats["pb_filled"] += 1

    return metadata, stats


def refill_from_cache(
    *,
    dry_run: bool = False,
    metadata_file: Path | None = None,
) -> dict[str, int]:
    """从本地缓存补齐 metadata.json。

    仅补缺失字段，不覆盖已有有效值。不联网，完全基于本地缓存。

    Args:
        dry_run: 仅统计不写入。
        metadata_file: 指定 metadata.json 路径，缺省用默认路径。

    Returns:
        各字段补齐统计。
    """
    target = metadata_file or METADATA_FILE
    metadata = load_metadata()

    conn = get_sqlite_conn(CACHE_DB, readonly=True)
    try:
        names = fetch_names_from_cache(conn)
        financials = fetch_financials_from_cache(conn)
    finally:
        conn.close()

    logger.info(f"stock_name_cache 中 A 股名称: {len(names)} 只")
    logger.info(f"financial_cache 中可补齐财务指标的 A 股: {len(financials)} 只")

    metadata, stats = refill_metadata(metadata, names, financials)

    logger.info(
        f"名称: 已有 {stats['name_already']} 只，本次补齐 {stats['name_filled']} 只"
    )
    logger.info(
        f"PE: 已有 {stats['pe_already']} 只，本次补齐 {stats['pe_filled']} 只"
    )
    logger.info(
        f"PB: 已有 {stats['pb_already']} 只，本次补齐 {stats['pb_filled']} 只"
    )

    if not dry_run:
        _atomic_write_json(target, cast("dict[str, object]", metadata))
        logger.info(f"✅ 已写入: {target}")
    else:
        logger.info("🔍 dry-run 模式，未写入文件")

    return stats


def main() -> None:
    """CLI 入口。"""
    import argparse

    parser = argparse.ArgumentParser(
        description="从本地 SQLite 缓存补齐 metadata.json（名称、PE、PB）"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅统计不写入",
    )
    parser.add_argument(
        "--metadata-file",
        type=Path,
        default=None,
        help="指定 metadata.json 路径（测试用）",
    )
    args = parser.parse_args()

    refill_from_cache(dry_run=args.dry_run, metadata_file=args.metadata_file)


if __name__ == "__main__":
    main()
