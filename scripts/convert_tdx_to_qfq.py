"""scripts.convert_tdx_to_qfq — 将缓存中 adjustflag='0' 的原始数据转写为前复权 '1'。

读取缓存中已有的原始不复权（adjustflag='0'）K 线，按 ticker 和日期范围，
从数据源获取同区间的前复权数据（adjustflag='1'），写入缓存。

复权因子由数据源（baostock/tonghuashun/akshare 等）直接提供，无需手动计算。

默认 dry-run，--apply 才写入；--mode skip|overwrite 控制已有 '1' 数据的处理：
  - skip（默认）：已有 '1' 数据则跳过，避免重复和不必要的写入。
  - overwrite：删除该 ticker 的所有 '1' 记录后重写，确保口径一致。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import get_provider_chain
from trade_krono_cli.cache import Cache
from trade_krono_cli.data_providers.factory import get_data_factory
from trade_krono_cli.logger import setup_logger

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.factory import DataProviderFactory

_MODES: frozenset[Literal["skip", "overwrite"]] = frozenset({"skip", "overwrite"})


def _is_a_stock(ticker: str) -> bool:
    """判断是否 A 股（沪深主板/创业板/科创板）。

    排除 bj 北交所、ETF、基金、债券、港股等非 A 股。
    """
    market, _, code = ticker.partition(".")
    if market == "sh":
        return code.startswith("6")  # 600/601/603/605/688/689
    if market == "sz":
        return code.startswith("0") or (code.startswith("3") and not code.startswith("399"))
    return False  # bj 及其他市场不导入


def _list_raw_tickers(cache: Cache, market: str) -> list[str]:
    """查询缓存中 adjustflag='0' 的所有 ticker。"""
    rows = cache._query_all(
        "SELECT DISTINCT ticker FROM kline_cache WHERE adjustflag='0'",
        (),
    )
    tickers = [r[0] for r in rows]
    if market != "a":
        tickers = [t for t in tickers if t.startswith(f"{market}.")]
    return sorted(tickers)


def _get_raw_date_range(cache: Cache, ticker: str) -> tuple[str, str] | None:
    """查询 adjustflag='0' 数据的日期范围。"""
    row = cache._query_one(
        "SELECT MIN(start), MAX(end) FROM kline_cache WHERE ticker=? AND adjustflag='0'",
        (ticker,),
    )
    if row and row[0] and row[1]:
        return row[0], row[1]
    return None


def _delete_qfq_records(cache: Cache, ticker: str) -> int:
    """删除指定 ticker 的所有 adjustflag='1' 记录，返回删除行数。"""
    count = [0]

    def _delete(conn) -> None:
        cur = conn.execute(
            "DELETE FROM kline_cache WHERE ticker=? AND freq='d' AND adjustflag='1'",
            (ticker,),
        )
        count[0] = cur.rowcount

    cache._transaction(_delete)
    return count[0]


def convert_tdx_to_qfq(
    cache: Cache | None = None,
    factory: DataProviderFactory | None = None,
    apply: bool = False,
    tickers: list[str] | None = None,
    market: str = "a",
    mode: Literal["skip", "overwrite"] = "skip",
) -> dict[str, int]:
    """将缓存中 adjustflag='0' 的原始数据转写为前复权 '1'。

    Parameters
    ----------
    cache : 缓存实例，None 时新建。
    factory : 数据源工厂，None 时使用全局单例。
    apply : 是否实际写入缓存，False 时仅 dry-run 体检。
    tickers : 只转写指定股票列表，None 时处理该市场全部 '0' 数据。
    market : 市场范围，"a"(沪深北)、"sh"/"sz"/"bj"。
    mode : 已有 adjustflag='1' 数据的处理策略，"skip" 跳过、"overwrite" 删除后重写。

    Returns
    -------
    {"imported": int, "skipped": int, "failed": int}
    """
    setup_logger()
    if cache is None:
        cache = Cache()
    if factory is None:
        factory = get_data_factory()

    if mode not in _MODES:
        msg = f"不支持的 mode: {mode}，可选 {sorted(_MODES)}"
        raise ValueError(msg)

    stats = {"imported": 0, "skipped": 0, "failed": 0}

    all_raw = _list_raw_tickers(cache, market)
    ticker_filter = set(tickers) if tickers else None
    todo = [t for t in all_raw if t in ticker_filter] if ticker_filter is not None else all_raw
    # 只处理 A 股，排除 bj 北交所、ETF、基金、债券、港股等非 A 股
    todo = [t for t in todo if _is_a_stock(t)]
    processed: set[str] = set()

    for ticker in todo:
        processed.add(ticker)
        try:
            raw_range = _get_raw_date_range(cache, ticker)
            if raw_range is None:
                stats["skipped"] += 1
                logger.debug(f"{ticker}: 无 adjustflag='0' 数据，跳过")
                continue
            start, end = raw_range

            existing_range = cache.get_cached_date_range(ticker, "d", "1")
            if existing_range is not None:
                if mode == "skip":
                    stats["skipped"] += 1
                    logger.debug(
                        f"{ticker}: 已有 adjustflag='1' 数据 {existing_range[0]}~{existing_range[1]}，"
                        f"跳过（mode=skip）"
                    )
                    continue
                deleted = _delete_qfq_records(cache, ticker)
                logger.info(
                    f"{ticker}: 已删除 {deleted} 条旧 adjustflag='1' 记录，准备重写（mode=overwrite）"
                )

            if not apply:
                logger.info(
                    f"[dry-run] {ticker}: 转写 adjustflag='0' -> '1'，{start} ~ {end}"
                )
                stats["imported"] += 1
                continue

            provider_chain = get_provider_chain(ticker)
            df: pd.DataFrame | None = None
            last_err: Exception | None = None
            for provider_name in provider_chain:
                try:
                    provider = factory.get_provider(provider_name)
                    if provider is None or not getattr(provider, "supports_kline", False):
                        continue
                    result = provider.fetch_kline(
                        ticker, start, end, frequency="d", adjustflag="1"
                    )
                    if result is None or getattr(result, "is_empty", True):
                        continue
                    df = result.to_dataframe()
                    if df is None or len(df) == 0:
                        continue
                    break
                except Exception as e:
                    last_err = e
                    logger.debug(f"  {provider_name} 获取前复权失败 {ticker}: {e}")

            if df is None or len(df) == 0:
                stats["failed"] += 1
                logger.warning(
                    f"{ticker}: 所有数据源均未返回前复权数据，转写失败: {last_err}"
                )
                continue

            ts = pd.to_datetime(df["timestamps"])
            seg_start = ts.min().strftime("%Y-%m-%d")
            seg_end = ts.max().strftime("%Y-%m-%d")
            # adjustflag='1' 写入时会自动 repair_kline 清洗复权污染，并合并重叠区间
            cache.set_kline(
                ticker, seg_start, seg_end, "d", df, ttl=0.0, adjustflag="1"
            )
            stats["imported"] += 1
            logger.info(
                f"{ticker}: 已转写 {len(df)} 行，{seg_start} ~ {seg_end}，adjustflag=1"
            )

        except Exception as exc:
            stats["failed"] += 1
            logger.error(f"{ticker} 转写失败: {exc}")

    # 指定了 tickers 但未在 '0' 数据中找到的，计为跳过
    if ticker_filter is not None:
        stats["skipped"] += len(ticker_filter - processed)

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(
        description="将缓存中 adjustflag='0' 原始数据转写为前复权 '1'"
    )
    parser.add_argument(
        "--market",
        default="a",
        choices=["a", "sh", "sz", "bj"],
        help="只转写指定市场的 '0' 数据（默认 a=沪深北）",
    )
    parser.add_argument(
        "--tickers",
        default="",
        help='只转写指定股票，逗号分隔，如 "sh.600000,sz.000001"',
    )
    parser.add_argument(
        "--mode",
        default="skip",
        choices=["skip", "overwrite"],
        help='已有 adjustflag="1" 数据的处理策略：skip=跳过，overwrite=删除后重写（默认 skip）',
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际写入缓存（默认 dry-run，只体检不改库）",
    )
    args = parser.parse_args()

    only = [t.strip() for t in args.tickers.split(",") if t.strip()] or None
    stats = convert_tdx_to_qfq(
        market=args.market,
        apply=args.apply,
        tickers=only,
        mode=args.mode,
    )

    mode = "写入" if args.apply else "体检（dry-run）"
    logger.info(
        f"{mode}完成：转写 {stats['imported']} 只，跳过 {stats['skipped']} 只，失败 {stats['failed']} 只"
    )
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
