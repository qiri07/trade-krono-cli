"""scripts.prewarm_financial_cache — 财务缓存预热。

universe 财务阶段对每只候选股调 akshare（估值历史/财报分析/分红历史），
首次全量填充 financial_cache 耗时 ~1 小时。日常流程前预热一次，
之后 TTL 90 天内 universe 直接命中缓存，不再现场调用 API。

用法：
    uv run python scripts/prewarm_financial_cache.py                # 全量预热
    uv run python scripts/prewarm_financial_cache.py --limit 100    # 试跑
    uv run python scripts/prewarm_financial_cache.py --workers 8
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import expected_trading_day, load_metadata_index  # noqa: E402
from scripts.universe.financial import _fetch_one_financial  # noqa: E402
from trade_krono_cli.cache import get_cache  # noqa: E402


def _load_tickers() -> list[str]:
    """从 metadata.json 读取 A 股 ticker 列表（沪深带前缀，去重排序）。"""
    meta = load_metadata_index()
    tickers: set[str] = set()
    for key in meta:
        # load_metadata_index 已归一化键（sh.600519 / 600519 两种写法并存）
        if key.startswith(("sh.", "sz.")):
            tickers.add(key)
    return sorted(tickers)


def prewarm(
    tickers: list[str],
    date_str: str,
    workers: int,
) -> tuple[int, int]:
    """并发预热财务缓存。

    Returns:
        (成功写入条数, 总条数)。
    """
    cache = get_cache()
    ok = 0
    total = len(tickers)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(_fetch_one_financial, t, date_str, cache)
            for t in tickers
        ]
        for i, future in enumerate(futures, 1):
            _, data = future.result()
            if data:
                ok += 1
            if i % 200 == 0 or i == total:
                logger.info(f"预热进度: {i}/{total}（成功 {ok}）")
    return ok, total


def main() -> None:
    parser = argparse.ArgumentParser(description="财务缓存预热（financial_cache）")
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="并发度（默认 4，与 universe 财务阶段一致）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="仅预热前 N 只（0=全量）",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    args = parser.parse_args()

    date_str = args.date or expected_trading_day()
    tickers = _load_tickers()
    if args.limit > 0:
        tickers = tickers[: args.limit]

    logger.info(
        f"🚀 财务缓存预热: {len(tickers)} 只, 日期={date_str}, "
        f"workers={args.workers}"
    )
    ok, total = prewarm(tickers, date_str, args.workers)
    logger.info(f"✅ 预热完成: {ok}/{total} 只写入 financial_cache")


if __name__ == "__main__":
    main()
