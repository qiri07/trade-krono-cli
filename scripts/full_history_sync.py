#!/usr/bin/env python3
"""全量历史数据同步脚本 — 从2020-01-01开始重新拉取所有股票。

用途：确保所有股票都有完整的2020年至今的历史数据。
"""

from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from loguru import logger

from scripts._utils import CACHE_DB, get_provider_chain, get_sqlite_conn
from scripts._utils import get_all_tickers as _get_all_tickers
from trade_krono_cli.cache import get_cache
from trade_krono_cli.cli_commands.core import _load_env
from trade_krono_cli.data_providers.factory import get_data_factory

START_DATE = "2020-01-01"
END_DATE = "2026-10-07"
BATCH_SIZE = 100
WORKERS = int(os.getenv("FULL_SYNC_WORKERS", "1"))  # 串行执行，避免 API 限流；可通过环境变量调高
BATCH_DELAY = float(os.getenv("FULL_SYNC_BATCH_DELAY", "1.0"))  # 批次间隔（秒），进一步降低 API 压力
FETCH_TIMEOUT = 20

_load_env()


def _fetch_full_range(factory, ticker: str, provider_chain: list[str]) -> tuple[str, int, str]:
    """带超时的全量历史数据拉取。"""
    result_container: list[tuple[str, int, str]] = []
    error_container: list[Exception] = []

    def _fetch():
        try:
            for provider_name in provider_chain:
                try:
                    provider = factory.get_provider(provider_name)
                    if provider is None:
                        continue
                    result = provider.fetch_kline(
                        ticker, START_DATE, END_DATE, frequency="d", adjustflag="1"
                    )
                    if result is None or result.is_empty:
                        continue
                    df = result.to_dataframe()
                    if len(df) == 0:
                        continue
                    cache = get_cache()
                    ts = pd.to_datetime(df["timestamps"])
                    # 增量合并：保留 DB 中已有的记录，补充新历史数据
                    from io import BytesIO

                    conn = get_sqlite_conn(CACHE_DB)
                    row = conn.execute(
                        "SELECT data FROM kline_cache WHERE ticker = ?", (ticker,)
                    ).fetchone()
                    conn.close()
                    if row:
                        try:
                            existing_df = pd.read_pickle(BytesIO(row[0]))
                        except Exception:
                            existing_df = pd.DataFrame()
                        # 增量合并：保留现有数据 + 补充新数据（比现有最大日期更新的行）
                        cutoff = pd.Timestamp(
                            existing_df["timestamps"].max() if not existing_df.empty else ts.min()
                        )
                        new_rows = df[ts >= cutoff]
                        # 去除与新数据重叠的部分（保留新数据优先）
                        old_rows = df[ts < cutoff]
                        if len(new_rows) > 0:
                            combined = pd.concat([old_rows, new_rows], ignore_index=True)
                            combined = combined.sort_values("timestamps").reset_index(drop=True)
                            new_start = combined["timestamps"].min().strftime("%Y-%m-%d")
                            new_end = combined["timestamps"].max().strftime("%Y-%m-%d")
                            new_len = len(combined)
                        elif len(old_rows) > 0:
                            combined = old_rows
                            new_start = combined["timestamps"].min().strftime("%Y-%m-%d")
                            new_end = combined["timestamps"].max().strftime("%Y-%m-%d")
                            new_len = len(combined)
                        else:
                            new_start = ts.min().strftime("%Y-%m-%d")
                            new_end = ts.max().strftime("%Y-%m-%d")
                            new_len = len(df)
                            combined = df
                    else:
                        combined = df
                        new_start = ts.min().strftime("%Y-%m-%d")
                        new_end = ts.max().strftime("%Y-%m-%d")
                        new_len = len(df)
                    cache = get_cache()
                    cache.set_kline(
                        ticker,
                        new_start,
                        new_end,
                        "d",
                        combined,
                        ttl=0.0,
                    )
                    result_container.append((ticker, new_len, provider_name))
                    return
                except Exception as e:
                    logger.debug(f"  {provider_name} 失败 {ticker}: {e}")
            result_container.append((ticker, 0, "FAIL"))
        except Exception as e:
            error_container.append(e)
            result_container.append((ticker, 0, "ERROR"))

    thread = Thread(target=_fetch)
    thread.daemon = True
    thread.start()
    thread.join(timeout=FETCH_TIMEOUT)

    if thread.is_alive():
        logger.warning(f"  ⏱️  超时 {FETCH_TIMEOUT}s: {ticker}")
        return ticker, 0, "TIMEOUT"

    if error_container:
        return ticker, 0, f"ERROR: {error_container[0]}"

    return result_container[0] if result_container else (ticker, 0, "UNKNOWN")


def _filter_a_share_tickers(tickers: list[str]) -> list[str]:
    """过滤出沪深 A 股个股（剔除 ETF/北交所/港股/LOF 等）。

    全量同步优先保证 A 股个股数据完整；ETF/北交所/港股数据量大且
    选股流程对它们依赖低，可后续单独补。
    """
    from scripts._utils.ticker import is_bse_or_hk, is_etf_ticker

    return [
        t for t in tickers
        if not is_bse_or_hk(t) and not is_etf_ticker(t)
    ]


def main() -> None:
    logger.info(f"🚀 启动全量历史数据同步（{START_DATE} ~ {END_DATE}）")

    all_tickers = _get_all_tickers()
    logger.info(f"📋 缓存中共 {len(all_tickers)} 只证券")

    a_share_tickers = _filter_a_share_tickers(all_tickers)
    logger.info(
        f"🎯 A 股个股（剔除 ETF/北交所/港股）: {len(a_share_tickers)} 只，"
        f"跳过 {len(all_tickers) - len(a_share_tickers)} 只"
    )

    all_tickers = a_share_tickers

    factory = get_data_factory()

    total = len(all_tickers)
    success = 0
    failed = []
    start_time = time.time()

    for batch_start in range(0, total, BATCH_SIZE):
        batch = all_tickers[batch_start : batch_start + BATCH_SIZE]
        batch_num = batch_start // BATCH_SIZE + 1
        logger.info(f"📦 批次 {batch_num} [{batch_start + 1}~{batch_start + len(batch)}/{total}]")

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {
                pool.submit(_fetch_full_range, factory, t, get_provider_chain(t)): t for t in batch
            }
            for future in as_completed(futures):
                ticker, rows, provider_name = future.result()
                if rows > 0:
                    success += 1
                    if success % 100 == 0:
                        elapsed = time.time() - start_time
                        rate = success / elapsed * 3600 if elapsed > 0 else 0
                        eta = (total - success) / rate if rate > 0 else 0
                        logger.info(
                            f"  进度: {success}/{total} ({success * 100 / total:.1f}%) | "
                            f"速度: {rate:.0f}只/小时 | ETA: {eta / 60:.1f}分钟"
                        )
                else:
                    failed.append((ticker, provider_name))

        if BATCH_DELAY > 0:
            time.sleep(BATCH_DELAY)

    elapsed = time.time() - start_time
    logger.info(f"\n{'=' * 60}")
    logger.info("✅ 全量同步完成！")
    logger.info(f"   成功: {success}/{total} ({success * 100 / total:.1f}%)")
    logger.info(f"   失败: {len(failed)}")
    logger.info(f"   耗时: {elapsed / 60:.1f} 分钟")

    if failed:
        logger.info("\n❌ 失败股票（前20只）:")
        for t, p in failed[:20]:
            logger.info(f"   {t}: {p}")

    # 最终统计

    conn = get_sqlite_conn(CACHE_DB)
    cur = conn.cursor()
    total_records = cur.execute("SELECT COUNT(*) FROM kline_cache").fetchone()[0]
    distinct_tickers = cur.execute("SELECT COUNT(DISTINCT ticker) FROM kline_cache").fetchone()[0]
    latest_date = cur.execute("SELECT MAX(end) FROM kline_cache").fetchone()[0]
    since_2020 = cur.execute(
        "SELECT COUNT(DISTINCT ticker) FROM kline_cache WHERE start >= '2020-01-01'"
    ).fetchone()[0]
    conn.close()

    logger.info("\n📊 最终状态:")
    logger.info(f"   总记录: {total_records:,} 条")
    logger.info(f"   股票数: {distinct_tickers:,} 只")
    logger.info(f"   最新日期: {latest_date}")
    logger.info(f"   2020年数据: {since_2020}只 ({since_2020 * 100 / distinct_tickers:.1f}%)")


if __name__ == "__main__":
    main()
