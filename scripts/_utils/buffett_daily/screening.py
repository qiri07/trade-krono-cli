"""scripts._utils.buffett_daily.screening — 完整并行筛选流程。"""

from __future__ import annotations

import time

from loguru import logger

from scripts.universe_filter import consume_universe
from tests.buffett_cache import cache_clean, init_cache, load_all_cache, save_cache_to_db
from tests.buffett_screening import (
    _CONCURRENCY,
    StockMetrics,
    batch_valuations,
    get_all_stocks,
    run_screening,
    write_result_file,
)


def _run_full_screen(
    result_file: str,
    date_str: str,
    checkpoint_path: str | None = None,
) -> tuple[list[StockMetrics], list[StockMetrics], list[str], int, float]:
    """运行完整的巴菲特并行筛选流程。

    Parameters
    ----------
    result_file : str
        结果文件保存路径
    date_str : str
        日期字符串 YYYY-MM-DD
    checkpoint_path : str | None
        断点续传文件路径，非空时启用断点续传（中断后可从断点继续筛选）

    Returns
    -------
    tuple[list[StockMetrics], list[StockMetrics], list[str], int, float]
        (通过列表, 失败列表, 跳过股票代码列表, 过滤后样本数, 耗时秒数)
    """
    conn = init_cache()
    try:
        cleaned = cache_clean(conn)
        if cleaned > 0:
            logger.debug(f"缓存清理：清除 {cleaned} 条过期记录")

        cache = load_all_cache(conn)
        logger.info(
            f"缓存加载：估值 {len(cache.get('valuations', {}))}，财务 {len(cache.get('financials', {}))}"
        )

        # 1. 获取全量 A 股列表
        logger.info("  获取股票列表...")
        t0 = time.time()
        stocks = get_all_stocks(conn)
        elapsed_list = time.time() - t0
        logger.info(f"  获取 {len(stocks)} 只股票（{elapsed_list:.1f}s）")

        # 统一使用前置股票池过滤（剔除 ST/北交所/ETF/次新/停牌/低价/低流动性/小市值）
        ticker_list = [s.get("ticker", "") for s in stocks if s.get("ticker")]
        filtered_tickers = consume_universe(ticker_list, date_str, label="巴菲特筛选")
        filtered_set = set(filtered_tickers)
        filtered = [s for s in stocks if s.get("ticker", "") in filtered_set]
        logger.info(f"  过滤后 {len(filtered)} 只（统一前置股票池）")

        # 2. 批量获取估值快照
        logger.info("  获取估值数据...")
        t0 = time.time()
        thscodes = [s["thscode"] for s in filtered]
        vals, val_new_entries = batch_valuations(thscodes, conn, cache)
        cache["valuations"].update(val_new_entries)
        elapsed_val = time.time() - t0
        hit = sum(1 for k in thscodes if f"val_{k}" in cache.get("valuations", {}))
        miss = len(thscodes) - hit
        logger.info(
            f"  获取 {len(vals)} 只估值（{elapsed_val:.1f}s，缓存命中 {hit}，请求 {miss}）"
        )

        # 3. 并行筛选（启用断点续传，中断后可从断点继续）
        logger.info("  并行筛选...")
        results_pass, results_fail, skipped_no_val, elapsed_screen = run_screening(
            filtered, vals, conn, cache, concurrency=_CONCURRENCY, checkpoint_path=checkpoint_path
        )
        logger.info(
            f"  筛选完成：通过 {len(results_pass)} 只，失败 {len(results_fail)} 只，跳过 {skipped_no_val} 只"
        )

        # 4. 写入结果文件
        write_result_file(result_file, results_pass, results_fail)

        # 5. 保存缓存
        saved = save_cache_to_db(conn, cache)
        logger.info(f"  缓存已保存：{saved} 条新记录")

        return results_pass, results_fail, skipped_no_val, len(filtered), elapsed_screen
    finally:
        conn.close()
