#!/usr/bin/env python3
"""清理北交所重复记录脚本。

问题：check_data_integrity 发现 7,463 只北交所股票有重复记录（每只 2 条）。
原因：历史同步时可能将同一只股票以不同 adjustflag 写入，或多次同步导致重复。

解决：对于每只 bj.* 股票，保留最新/最完整的一条，删除重复。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from loguru import logger


def clean_bj_duplicates(cache_db: Path, dry_run: bool = True) -> dict:
    """清理 bj.* 股票的重复记录。

    策略：
    1. 找出所有 bj.* ticker
    2. 对每个 ticker，按 (start, end, adjustflag) 分组
    3. 同一 (start, end, adjustflag) 组内有多条 -> 保留 rowid 最大（最新写入）的一条
    4. 不同 adjustflag 视为不同数据，不删除（QFQ vs 不复权）

    Args:
        cache_db: pipeline_cache.db 路径
        dry_run: True 只统计不删除

    Returns:
        统计结果 dict
    """
    conn = sqlite3.connect(cache_db)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # 1. 找出所有 bj.* ticker
    cur.execute("SELECT DISTINCT ticker FROM kline_cache WHERE ticker LIKE 'bj.%' AND freq='d'")
    bj_tickers = [row['ticker'] for row in cur.fetchall()]
    logger.info(f"发现 {len(bj_tickers)} 只 bj.* 股票")

    total_duplicates = 0
    total_deleted = 0
    affected_tickers = 0

    for ticker in bj_tickers:
        # 查找重复：同一 (start, end, adjustflag) 多条
        cur.execute("""
            SELECT start, end, adjustflag, COUNT(*) as cnt, MAX(rowid) as keep_id
            FROM kline_cache
            WHERE ticker=? AND freq='d'
            GROUP BY start, end, adjustflag
            HAVING cnt > 1
        """, (ticker,))

        dup_groups = cur.fetchall()
        if not dup_groups:
            continue

        affected_tickers += 1
        ticker_dup = sum(g['cnt'] - 1 for g in dup_groups)
        total_duplicates += ticker_dup

        if not dry_run:
            for g in dup_groups:
                # 删除除 keep_id 外的重复行
                cur.execute("""
                    DELETE FROM kline_cache
                    WHERE ticker=? AND start=? AND end=? AND adjustflag=? AND rowid != ?
                """, (ticker, g['start'], g['end'], g['adjustflag'], g['keep_id']))
                total_deleted += g['cnt'] - 1

            conn.commit()

        logger.info(f"  {ticker}: {len(dup_groups)} 组重复, 共 {ticker_dup} 行多余")

    if not dry_run:
        # VACUUM 回收空间
        cur.execute("VACUUM")

    conn.close()

    result = {
        "total_tickers": len(bj_tickers),
        "affected_tickers": affected_tickers,
        "total_duplicate_rows": total_duplicates,
        "deleted_rows": total_deleted if not dry_run else 0,
        "dry_run": dry_run,
    }
    return result


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="清理北交所重复 K 线记录")
    parser.add_argument("--apply", action="store_true", help="实际执行删除（默认 dry-run）")
    args = parser.parse_args()

    cache_db = Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db")
    if not cache_db.exists():
        logger.error(f"数据库不存在: {cache_db}")
        return

    logger.info(f"{'DRY-RUN' if not args.apply else 'APPLY'} 模式：清理 bj.* 重复记录")
    result = clean_bj_duplicates(cache_db, dry_run=not args.apply)

    logger.info("=" * 50)
    logger.info("清理结果:")
    logger.info(f"  总 bj.* 股票: {result['total_tickers']}")
    logger.info(f"  有重复的股票: {result['affected_tickers']}")
    logger.info(f"  重复行总数: {result['total_duplicate_rows']}")
    logger.info(f"  {'已删除' if args.apply else '待删除'} 行数: {result['deleted_rows']}")
    logger.info("=" * 50)


if __name__ == "__main__":
    main()
