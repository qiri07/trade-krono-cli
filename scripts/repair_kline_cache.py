"""修复 kline_cache 中已固化的复权口径污染。

背景
----
``kline_cache`` 由多段增量抓取合并而成。当停牌占位符被写成后复权价，或某段增量
数据来自另一套复权口径时，序列中会出现 50% 以上的假跳变。例如 sh.600323 在
2026-04-22/23 混入两行 ``close=104.41``（正常价约 31），把 3 年真实最高位伪装成
21.8% 的「历史低位」，导致五必筛选误报。

修复逻辑见 :mod:`trade_krono_cli.kline_quality`：删除零成交平线占位符，并以行数
最多的价格段为基准重标定其余各段（不用「最后一段」为准——尾部也可能是脏段）。

用法
----
    uv run python scripts/repair_kline_cache.py                # 只体检，不写库
    uv run python scripts/repair_kline_cache.py --apply        # 修复并写回缓存
    uv run python scripts/repair_kline_cache.py --apply --market a   # 只修 A 股
    uv run python scripts/repair_kline_cache.py --tickers sh.600323,sh.600028

脚本默认 dry-run，必须显式 ``--apply`` 才会改动生产缓存。修复后仍存在严重异常的
标的（减法复权、数据源坏行）会单独列出，需人工核对数据源。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from loguru import logger

from trade_krono_cli.cache import Cache
from trade_krono_cli.config import get_settings
from trade_krono_cli.kline_quality import (
    KlineAudit,
    KlineRepairReport,
    audit_kline,
    repair_kline,
)
from trade_krono_cli.logger import setup_logger

A_SHARE_PREFIXES: tuple[str, ...] = (
    "600",
    "601",
    "603",
    "605",
    "688",
    "000",
    "001",
    "002",
    "003",
    "300",
    "301",
)


def _market_of(ticker: str) -> str:
    """按代码归类市场：a / etf / hk / bj / index / other。"""
    if ticker.startswith("hk."):
        return "hk"
    if ticker.startswith("bj."):
        return "bj"
    if ticker.startswith("sh.000") or ticker.startswith("sz.399"):
        return "index"
    code = ticker.split(".")[-1]
    if ticker.startswith("sh.") and code[:2] in ("51", "58"):
        return "etf"
    if ticker.startswith("sz.") and code[:3] in ("156", "158", "159"):
        return "etf"
    if code[:3] in A_SHARE_PREFIXES:
        return "a"
    return "other"


def _load_merged(con: sqlite3.Connection, ticker: str) -> tuple[pd.DataFrame | None, float]:
    """读取某只股票全部分片并合并，返回 (合并数据, ttl)。"""
    rows = con.execute(
        "SELECT data, ttl FROM kline_cache WHERE ticker=? AND freq='d' AND adjustflag='1'",
        (ticker,),
    ).fetchall()
    frames: list[pd.DataFrame] = []
    for data, _ttl in rows:
        if data is None:
            continue
        try:
            frames.append(pd.read_pickle(BytesIO(data)))
        except (OSError, ValueError, EOFError) as exc:
            logger.warning(f"{ticker} 分片反序列化失败，已跳过: {exc}")
    if not frames:
        return None, 0.0
    merged = (
        pd.concat(frames)
        .drop_duplicates(subset=["timestamps"], keep="last")
        .sort_values("timestamps")
        .reset_index(drop=True)
    )
    ttl = min(float(row[1]) for row in rows)
    return merged, ttl


def _list_tickers(
    con: sqlite3.Connection,
    only: list[str] | None,
    market: str = "all",
) -> list[str]:
    """列出待处理 ticker；``market`` 为 ``all`` 时不做市场过滤。"""
    if only:
        return only
    tickers = [
        row[0]
        for row in con.execute(
            "SELECT DISTINCT ticker FROM kline_cache WHERE freq='d' AND adjustflag='1' "
            "ORDER BY ticker"
        )
    ]
    if market == "all":
        return tickers
    return [ticker for ticker in tickers if _market_of(ticker) == market]


def main() -> int:
    parser = argparse.ArgumentParser(description="修复 kline_cache 复权口径污染")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="写回修复结果（默认只体检，不改动缓存）",
    )
    parser.add_argument(
        "--tickers",
        default="",
        help="只处理指定股票，逗号分隔，如 sh.600323,sh.600028",
    )
    parser.add_argument(
        "--market",
        default="all",
        choices=("all", "a", "hk", "etf", "bj", "index", "other"),
        help="只处理指定市场（默认 all）",
    )
    args = parser.parse_args()

    setup_logger()
    db_path = get_settings().cache_dir / "pipeline_cache.db"
    con = sqlite3.connect(str(db_path))
    cache = Cache()
    only = [t.strip() for t in args.tickers.split(",") if t.strip()] or None
    tickers = _list_tickers(con, only, args.market)
    mode = "修复写回" if args.apply else "体检（dry-run）"
    logger.info(f"开始{mode}: {len(tickers)} 只，市场={args.market}，数据库 {db_path}")

    changed: list[KlineRepairReport] = []
    skipped: dict[str, int] = {}
    residual: list[KlineAudit] = []
    failed = 0
    for index, ticker in enumerate(tickers, start=1):
        try:
            merged, ttl = _load_merged(con, ticker)
            if merged is None or merged.empty:
                continue
            repaired, report = repair_kline(merged, ticker)
            if report.skipped_reason:
                skipped[report.skipped_reason] = skipped.get(report.skipped_reason, 0) + 1
            if not report.changed or repaired is None:
                continue
            changed.append(report)
            # 修复后复检：减法复权/数据源坏行无法靠重标定解决，必须暴露出来。
            audit = audit_kline(repaired, ticker)
            if audit.severe:
                residual.append(audit)
            if args.apply:
                start = repaired["timestamps"].min().strftime("%Y-%m-%d")
                end = repaired["timestamps"].max().strftime("%Y-%m-%d")
                cache.set_kline(ticker, start, end, "d", repaired, ttl=ttl)
        except (sqlite3.Error, KeyError, ValueError) as exc:
            failed += 1
            logger.warning(f"{ticker} 处理失败: {exc}")
        if index % 1000 == 0:
            logger.info(f"进度 {index}/{len(tickers)}，已发现 {len(changed)} 只需修复")

    removed = sum(r.removed_flat_rows for r in changed)
    rescaled = sum(r.rescaled_rows for r in changed)
    logger.info(
        f"完成：{len(changed)} 只存在污染，删除占位符 {removed} 行，"
        f"重标定 {rescaled} 行，失败 {failed} 只"
    )
    if skipped:
        detail = "，".join(f"{reason} {count} 只" for reason, count in skipped.items())
        logger.info(f"跳过重标定：{detail}")
    if residual:
        logger.warning(f"修复后仍有严重异常 {len(residual)} 只（需人工核对数据源）：")
        for audit in residual[:15]:
            logger.warning(f"  {audit.ticker:<12} {audit.describe()}")

    for report in sorted(changed, key=lambda r: r.rescaled_rows, reverse=True)[:20]:
        logger.info(
            f"  {report.ticker:<12} 占位符 {report.removed_flat_rows:>4} 行  "
            f"重标定 {report.rescaled_rows:>5} 行  ({report.basis_breaks} 处跳变)"
        )

    con.close()
    cache.close()
    if not args.apply and changed:
        logger.info("当前为 dry-run，如需写回请追加 --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
