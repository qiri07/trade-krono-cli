#!/usr/bin/env python3
"""fix_missing_kline_all_sources.py — 对缺少今日数据的股票，尝试所有数据源（mootdx/TDX 优先）补齐。

策略：对每只股票按优先级依次尝试数据源，任一源成功即写入并跳过该股票，
避免对无数据股票（如停牌）逐个源穷尽重试，显著提升速度。

用法：
    uv run python scripts/fix_missing_kline_all_sources.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.fill_missing.cli import (
    _has_today_data,
    _in_market_scope,
    _is_eligible_ticker,
    get_data_factory,
    get_expected_date,
)
from scripts.fill_missing.constants import FETCH_TIMEOUT
from scripts.fill_missing.fetch import merge_with_cached
from trade_krono_cli.cache import get_cache
from trade_krono_cli.data_providers.factory._kline import fetch_kline_from_provider

# 第一层：本地 TDX (mootdx) —— 最快，优先尝试
PRIMARY_SOURCES = ["mootdx", "baostock"]
# 第二层：其余网络数据源
FALLBACK_SOURCES = ["akshare", "tushare", "efinance", "easyquotation"]

SOURCE_ORDER = PRIMARY_SOURCES + FALLBACK_SOURCES

SYNC_PLAN_PATH = Path("outputs/results/sync_plan_20261219.json")


def main() -> None:
    plan_path = SYNC_PLAN_PATH
    if not plan_path.exists():
        print(f"❌ 补拉计划文件不存在: {plan_path}")
        sys.exit(1)

    with open(plan_path) as f:
        plan = json.load(f)

    need_today = plan["kline"]["need_today_tickers"]
    print(f"计划中 need_today_tickers: {len(need_today)} 只")

    today = get_expected_date()
    print(f"期望交易日: {today}")

    scope = frozenset({"a"})
    need_today = [
        t
        for t in need_today
        if _is_eligible_ticker(t) and _in_market_scope(t, scope)
    ]
    print(f"过滤后（ETF/北交所剔除，市场=a）: {len(need_today)} 只")

    need_today = [t for t in need_today if not _has_today_data(t, today)]
    print(f"跳过已有今日数据后，实际需要拉取: {len(need_today)} 只")

    factory = get_data_factory()
    cache = get_cache()

    success = 0
    failed: list[str] = []
    source_stats: dict[str, int] = {s: 0 for s in SOURCE_ORDER}

    batch_size = 10
    for batch_start in range(0, len(need_today), batch_size):
        batch = need_today[batch_start : batch_start + batch_size]
        print(f"\n  批次 [{batch_start + 1}~{batch_start + len(batch)}/{len(need_today)}]")

        for ticker in batch:
            got = False
            # 第一层：本地 TDX + baostock，通常最快
            for source in PRIMARY_SOURCES:
                try:
                    start_date = (
                        time.strftime(
                            "%Y-%m-%d",
                            time.localtime(time.time() - 86400 * 10),
                        )
                    )
                    result = fetch_kline_from_provider(
                        factory,
                        source,
                        ticker,
                        start_date,
                        today,
                        timeout_sec=FETCH_TIMEOUT,
                    )
                    if result is not None and not result.is_empty:
                        df = result.to_dataframe()
                        combined = merge_with_cached(cache, ticker, df)
                        cache.set_kline(
                            ticker,
                            combined["timestamps"].min().strftime("%Y-%m-%d"),
                            combined["timestamps"].max().strftime("%Y-%m-%d"),
                            "d",
                            combined,
                            ttl=0.0,
                        )
                        success += 1
                        source_stats[source] += 1
                        print(
                            f"    ✅ [{batch_start + 1}~{batch_start + len(batch)}/{len(need_today)}] {ticker}: {source} {len(df)}条"
                        )
                        got = True
                        break
                except Exception:
                    continue

            # 第二层：若前两源均无数据，尝试其余网络数据源
            if not got:
                for source in FALLBACK_SOURCES:
                    try:
                        start_date = (
                            time.strftime(
                                "%Y-%m-%d",
                                time.localtime(time.time() - 86400 * 10),
                            )
                        )
                        result = fetch_kline_from_provider(
                            factory,
                            source,
                            ticker,
                            start_date,
                            today,
                            timeout_sec=FETCH_TIMEOUT,
                        )
                        if result is not None and not result.is_empty:
                            df = result.to_dataframe()
                            combined = merge_with_cached(cache, ticker, df)
                            cache.set_kline(
                                ticker,
                                combined["timestamps"].min().strftime("%Y-%m-%d"),
                                combined["timestamps"].max().strftime("%Y-%m-%d"),
                                "d",
                                combined,
                                ttl=0.0,
                            )
                            success += 1
                            source_stats[source] += 1
                            print(
                                f"    ✅ [{batch_start + 1}~{batch_start + len(batch)}/{len(need_today)}] {ticker}: {source} {len(df)}条"
                            )
                            got = True
                            break
                    except Exception:
                        continue

            if not got:
                failed.append(ticker)

            time.sleep(0.3)  # 短延迟，避免限流

        time.sleep(1)  # 批次间短暂暂停

    print()
    print(f"结果: 成功 {success}/{len(need_today)}, 失败 {len(failed)}/{len(need_today)}")
    print(f"按数据源统计: {source_stats}")
    if failed:
        print(f"仍失败的股票（前50）: {failed[:50]}")


if __name__ == "__main__":
    main()
