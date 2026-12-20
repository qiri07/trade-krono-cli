#!/usr/bin/env python3
"""清理港股 QFQ 数据异常。

问题：港股 QFQ 数据严重损坏（日期乱序、价格异常、因子错误）。
原因：数据源层面的 QFQ 转换失败，非因子一致性问题。

策略：删除所有 hk.* adjustflag=1 (QFQ) 记录，仅保留 adjustflag=0 (不复权)。
后续如需 QFQ，需在数据源层修复后重新生成。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from loguru import logger


def clean_hk_qfq(cache_db: Path, dry_run: bool = True) -> dict:
    """清理港股 QFQ 异常数据。

    Args:
        cache_db: pipeline_cache.db 路径
        dry_run: True 只统计不删除

    Returns:
        统计结果 dict
    """
    conn = sqlite3.connect(cache_db)
    cur = conn.cursor()

    # 1. 统计 hk.* QFQ 记录
    cur.execute("""
        SELECT ticker, COUNT(*) as cnt
        FROM kline_cache
        WHERE ticker LIKE 'hk.%' AND freq='d' AND adjustflag='1'
        GROUP BY ticker
    """)
    hk_qfq = cur.fetchall()

    total_tickers = len(hk_qfq)
    total_rows = sum(cnt for _, cnt in hk_qfq)

    logger.info(f"发现 {total_tickers} 只 hk.* 股票有 QFQ 数据，共 {total_rows} 行")

    # 2. 删除 hk.* adjustflag=1
    if not dry_run:
        cur.execute("DELETE FROM kline_cache WHERE ticker LIKE 'hk.%' AND freq='d' AND adjustflag='1'")
        deleted = cur.rowcount
        conn.commit()
        logger.info(f"已删除 {deleted} 行 hk.* QFQ 数据")

        # VACUUM 回收空间
        cur.execute("VACUUM")
    else:
        deleted = total_rows

    conn.close()

    return {
        "total_tickers": total_tickers,
        "total_qfq_rows": total_rows,
        "deleted_rows": deleted,
        "dry_run": dry_run,
    }


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="清理港股 QFQ 异常数据")
    parser.add_argument("--apply", action="store_true", help="实际执行删除（默认 dry-run）")
    args = parser.parse_args()

    cache_db = Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db")
    if not cache_db.exists():
        logger.error(f"数据库不存在: {cache_db}")
        return

    logger.info(f"{'DRY-RUN' if not args.apply else 'APPLY'} 模式：清理 hk.* QFQ 异常数据")
    result = clean_hk_qfq(Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db"), dry_run=not args.apply)

    logger.info("=" * 50)
    logger.info("清理结果:")
    logger.info(f"  总 hk.* 股票: {result['total_tickers']}")
    logger.info(f"  总 QFQ 行数: {result['total_qfq_rows']}")
    logger.info(f"  {'已删除' if args.apply else '待删除'} 行数: {result['deleted_rows']}")
    logger.info("=" * 50)


if __name__ == "__main__":
    main()
