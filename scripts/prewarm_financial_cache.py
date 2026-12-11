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
from scripts.universe.financial import (  # noqa: E402
    _VALUATION_FIELDS,
    _fetch_one_financial,
)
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
    *,
    include_valuation: bool = True,
) -> tuple[int, int]:
    """并发预热财务缓存。

    Args:
        include_valuation: False 时只写财报段（盘中预热用，估值段留待
            收盘后 universe 阶段部分命中补全）。

    Returns:
        (成功写入条数, 总条数)。
    """
    cache = get_cache()
    ok = 0
    total = len(tickers)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                _fetch_one_financial, t, date_str, cache,
                include_valuation=include_valuation,
            )
            for t in tickers
        ]
        for i, future in enumerate(futures, 1):
            _, data = future.result()
            if data:
                ok += 1
            if i % 200 == 0 or i == total:
                logger.info(f"预热进度: {i}/{total}（成功 {ok}）")
    return ok, total


# stable 阵营细筛依赖的多期字段（批量财报优化上线前的旧条目缺失）
_MULTI_PERIOD_FIELDS: tuple[str, ...] = (
    "roe_median_5y_10y",
    "net_profit_3y_all_positive",
    "operating_cashflow_3y_sum_positive",
)


def backfill_valuation(
    tickers: list[str],
    date_str: str,
    workers: int,
) -> tuple[int, int]:
    """盘后补估值段：仅对已有财报段条目补缺失的估值字段。

    盘中预热（--skip-valuation）写入的条目缺估值字段，本函数只补该段；
    无缓存条目的股票跳过（属「盘后拉取全部数据」的范畴）。

    Returns:
        (成功补全条数, 待补条数)。
    """
    cache = get_cache()
    pending: list[str] = []
    for t in tickers:
        d = cache.get_financial(t, date_str)
        if d and any(d.get(k) is None for k in _VALUATION_FIELDS):
            pending.append(t)

    logger.info(
        f"📊 待补估值段: {len(pending)}/{len(tickers)} 只"
        f"（已有财报段、缺 {', '.join(_VALUATION_FIELDS)}）"
    )
    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(_fetch_one_financial, t, date_str, cache)
            for t in pending
        ]
        for i, future in enumerate(futures, 1):
            _, data = future.result()
            if data and all(
                data.get(k) is not None for k in _VALUATION_FIELDS
            ):
                ok += 1
            if i % 200 == 0 or i == len(pending):
                logger.info(f"补估值进度: {i}/{len(pending)}（完整 {ok}）")
    return ok, len(pending)


def refresh_incomplete(
    tickers: list[str],
    date_str: str,
    workers: int,
) -> tuple[int, int]:
    """补齐旧缓存条目缺失的多期字段（force 重新抓取并覆盖写回）。

    批量财报优化（yjbb 命中跳过逐只调用）上线前的预热条目只有单期
    字段；stable 阵营细筛依赖多期字段（缺失即不通过）。仅刷新
    stable 阵营且缺字段的条目——cycle/other 阵营按单期近似语义
    不需要多期字段，新条目随正常预热自然完整。

    Returns:
        (成功补齐条数, 待刷新条数)。
    """
    from scripts.universe.screen import _classify_industry_camp  # noqa: PLC0415

    cache = get_cache()
    stale: list[str] = []
    for t in tickers:
        d = cache.get_financial(t, date_str)
        if not d or _classify_industry_camp(d.get("industry")) != "stable":
            continue
        if any(d.get(k) is None for k in _MULTI_PERIOD_FIELDS):
            stale.append(t)

    logger.info(
        f"🔧 待补齐多期字段: {len(stale)}/{len(tickers)} 只"
        f"（stable 阵营且缺 {', '.join(_MULTI_PERIOD_FIELDS)}）"
    )
    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                _fetch_one_financial, t, date_str, cache,
                force=True, include_valuation=False,
            )
            for t in stale
        ]
        for i, future in enumerate(futures, 1):
            _, data = future.result()
            if data and all(data.get(k) is not None for k in _MULTI_PERIOD_FIELDS):
                ok += 1
            if i % 100 == 0 or i == len(stale):
                logger.info(f"补齐进度: {i}/{len(stale)}（完整 {ok}）")
    return ok, len(stale)


def main() -> None:
    parser = argparse.ArgumentParser(description="财务缓存预热（financial_cache）")
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="并发度（默认 2，与 universe 财务阶段一致；同一接口最大并发 2）",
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
    parser.add_argument(
        "--refresh-incomplete",
        action="store_true",
        help="仅补齐旧条目缺失的多期字段（stable 阵营，force 重抓）",
    )
    parser.add_argument(
        "--skip-valuation",
        action="store_true",
        help="只写财报段（盘中预热用：估值依赖收盘价，留待收盘后 "
        "universe 阶段部分命中补全）",
    )
    parser.add_argument(
        "--valuation-only",
        action="store_true",
        help="仅补估值段（盘后拉取数据：只对已有财报段条目补 PE/PB/分位）",
    )
    args = parser.parse_args()

    date_str = args.date or expected_trading_day()
    tickers = _load_tickers()
    if args.limit > 0:
        tickers = tickers[: args.limit]

    if args.refresh_incomplete:
        logger.info(
            f"🔧 财务缓存补齐模式: {len(tickers)} 只, 日期={date_str}, "
            f"workers={args.workers}"
        )
        ok, total = refresh_incomplete(tickers, date_str, args.workers)
        logger.info(f"✅ 补齐完成: {ok}/{total} 只多期字段完整")
        return

    if args.valuation_only:
        logger.info(
            f"📊 估值段补全模式: {len(tickers)} 只, 日期={date_str}, "
            f"workers={args.workers}"
        )
        ok, total = backfill_valuation(tickers, date_str, args.workers)
        logger.info(f"✅ 估值补全完成: {ok}/{total} 只")
        return

    logger.info(
        f"🚀 财务缓存预热: {len(tickers)} 只, 日期={date_str}, "
        f"workers={args.workers}"
        + ("（仅财报段，盘中模式）" if args.skip_valuation else "")
    )
    ok, total = prewarm(
        tickers, date_str, args.workers,
        include_valuation=not args.skip_valuation,
    )
    logger.info(f"✅ 预热完成: {ok}/{total} 只写入 financial_cache")


if __name__ == "__main__":
    main()
