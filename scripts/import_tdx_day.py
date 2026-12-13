"""scripts.import_tdx_day — 导入通达信本地 .day 日线数据到项目缓存。

从通达信客户端本地 ``vipdoc`` 目录读取沪深北日线（.day 文件），
解析为标准 K 线 DataFrame，写入 ``pipeline_cache.db`` 的 ``kline_cache`` 表。

通达信 .day 文件格式：每条记录 32 字节，小端序：
  日期(int, YYYYMMDD) + 开/高/低/收(each int, 价格×100) + 成交额(float) + 成交量(int) + 持仓量(int)

导入的数据为原始不复权价格，写入时 ``adjustflag='0'``，TTL 为永久（0）。
下游选股脚本默认使用 ``adjustflag='1'``（前复权），如需让本地数据参与选股，
请先结合复权因子做前复权处理，或将缓存中的 adjustflag='0' 数据转写为 '1'。

用法：
    uv run python scripts/import_tdx_day.py                         # dry-run，只体检不写库
    uv run python scripts/import_tdx_day.py --apply                 # 实际写入缓存
    uv run python scripts/import_tdx_day.py --apply --tickers "sh.600000,sz.000001"
    uv run python scripts/import_tdx_day.py --market bj             # 只导入北交所
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path
from typing import Final

import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trade_krono_cli.cache import Cache
from trade_krono_cli.logger import setup_logger

# 通达信 .day 文件：32 字节/条，小端序
# 日期(uint32) + 开(uint32) + 高(uint32) + 低(uint32) + 收(uint32) + 成交额(float32) + 成交量(uint32) + 持仓量(uint32)
_DAY_RECORD_FMT: Final = struct.Struct("<IIIIIfII")
_DAY_RECORD_SIZE: Final = 32

# 通达信存储价格为整数，实际价格 = 存储值 / 100
_PRICE_SCALE: Final = 100.0

# 市场 -> (vipdoc 子目录, 文件名前缀)
_MARKET_DIRS: Final[dict[str, tuple[str, str]]] = {
    "sh": ("sh", "sh"),
    "sz": ("sz", "sz"),
    "bj": ("bj", "bj"),
}

# 支持的市场集合（market="a" 时展开）
_A_SHARE_MARKETS: Final[tuple[str, ...]] = ("sh", "sz", "bj")


def parse_day_file(path: Path) -> list[tuple]:
    """解析单个 .day 文件，返回原始元组列表。

    每个元组：(date_int, open_raw, high_raw, low_raw, close_raw, amount, volume, open_interest)
    """
    data = path.read_bytes()
    if len(data) % _DAY_RECORD_SIZE != 0:
        logger.warning(f"{path.name} 文件大小 {len(data)} 不是 {_DAY_RECORD_SIZE} 的倍数，可能截断")
    return list(_DAY_RECORD_FMT.iter_unpack(data))


def day_records_to_dataframe(records: list[tuple], ticker: str) -> pd.DataFrame:
    """将 .day 原始记录转换为标准 K 线 DataFrame。

    列：timestamps, open, high, low, close, volume, amount
    价格除以 100 还原为元；成交量为股数；成交额为元。
    """
    columns = ["timestamps", "open", "high", "low", "close", "volume", "amount"]
    if not records:
        return pd.DataFrame(columns=columns)

    rows: list[dict] = []
    for rec in records:
        date_int = rec[0]
        date_str = str(date_int)
        if len(date_str) != 8:
            logger.debug(f"{ticker} 跳过非法日期 {date_int}")
            continue
        ts = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
        rows.append(
            {
                "timestamps": ts,
                "open": rec[1] / _PRICE_SCALE,
                "high": rec[2] / _PRICE_SCALE,
                "low": rec[3] / _PRICE_SCALE,
                "close": rec[4] / _PRICE_SCALE,
                "volume": float(rec[6]),
                "amount": float(rec[5]),
            }
        )

    if not rows:
        return pd.DataFrame(columns=columns)

    df = pd.DataFrame(rows)
    df["timestamps"] = pd.to_datetime(df["timestamps"], errors="coerce")
    df = df.dropna(subset=["timestamps"])
    df = df.sort_values("timestamps").reset_index(drop=True)
    return df


def discover_tickers(vipdoc_dir: Path, market: str) -> list[tuple[str, Path]]:
    """发现指定市场的所有 .day 文件，返回 ``[(ticker, file_path), ...]``。"""
    if market not in _MARKET_DIRS:
        msg = f"不支持的市场: {market}"
        raise ValueError(msg)
    sub_dir, prefix = _MARKET_DIRS[market]
    lday_dir = vipdoc_dir / sub_dir / "lday"
    if not lday_dir.is_dir():
        logger.debug(f"目录不存在，跳过: {lday_dir}")
        return []
    results: list[tuple[str, Path]] = []
    for file_path in sorted(lday_dir.glob(f"{prefix}*.day")):
        stem = file_path.stem  # 如 sh600000 / bj920158
        code = stem[len(prefix) :]  # 去掉交易所前缀
        ticker = f"{market}.{code}"
        results.append((ticker, file_path))
    return results


def import_tdx_day(
    vipdoc_dir: Path,
    market: str = "a",
    apply: bool = False,
    tickers: list[str] | None = None,
) -> dict[str, int]:
    """导入通达信 .day 日线数据到项目缓存。

    Parameters
    ----------
    vipdoc_dir : 通达信 vipdoc 目录路径。
    market : 市场范围，"a"(沪深北)、"sh"/"sz"/"bj"、"all"(等同 "a")。
    apply : 是否实际写入缓存，False 时仅 dry-run 体检。
    tickers : 只处理指定股票列表，None 时处理该市场全部。

    Returns
    -------
    {"imported": int, "skipped": int, "failed": int}
    """
    setup_logger()
    cache = Cache()
    try:
        markets = list(_A_SHARE_MARKETS) if market in ("a", "all") else [market]

        stats = {"imported": 0, "skipped": 0, "failed": 0}
        ticker_filter = set(tickers) if tickers else None
        processed: set[str] = set()

        for m in markets:
            all_files = discover_tickers(vipdoc_dir, m)
            if ticker_filter is not None:
                all_files = [(t, p) for t, p in all_files if t in ticker_filter]

            for ticker, file_path in all_files:
                processed.add(ticker)
                try:
                    records = parse_day_file(file_path)
                    if not records:
                        stats["skipped"] += 1
                        continue

                    df = day_records_to_dataframe(records, ticker)
                    if df.empty:
                        stats["skipped"] += 1
                        continue

                    if not apply:
                        first = df["timestamps"].min().strftime("%Y-%m-%d")
                        last = df["timestamps"].max().strftime("%Y-%m-%d")
                        logger.info(
                            f"[dry-run] {ticker}: {len(df)} 行，{first} ~ {last}，文件 {file_path.name}"
                        )
                        stats["imported"] += 1
                        continue

                    # ── 增量导入：仅写入缓存中缺失的日期范围 ──
                    # 查询 adjustflag='0' 的最新 end 日期，避免对已有历史数据重复计算
                    cached_end_row = cache._query_one(
                        "SELECT MAX(end) FROM kline_cache WHERE ticker=? AND freq='d' AND adjustflag='0'",
                        (ticker,),
                    )
                    cached_end = cached_end_row[0] if cached_end_row and cached_end_row[0] else None

                    if cached_end:
                        new_df = df[df["timestamps"] > pd.Timestamp(cached_end)]
                        if new_df.empty:
                            stats["skipped"] += 1
                            logger.debug(f"{ticker}: 缓存已至 {cached_end}，无新数据，跳过")
                            continue
                        df = new_df

                    start = df["timestamps"].min().strftime("%Y-%m-%d")
                    end = df["timestamps"].max().strftime("%Y-%m-%d")
                    # adjustflag='0' 标记为原始不复权价格，TTL=0 表示永久缓存
                    cache.set_kline(ticker, start, end, "d", df, ttl=0.0, adjustflag="0")
                    stats["imported"] += 1
                    logger.info(f"{ticker}: 已写入 {len(df)} 行，{start} ~ {end}，adjustflag=0")

                except (OSError, struct.error, ValueError, KeyError) as exc:
                    stats["failed"] += 1
                    logger.error(f"{ticker} 导入失败: {exc}")

        # 指定了 tickers 但未在本地找到对应 .day 文件的，计为跳过（不视为失败）
        if ticker_filter is not None:
            stats["skipped"] += len(ticker_filter - processed)

        return stats
    finally:
        cache.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="导入通达信本地 .day 日线数据到项目缓存")
    parser.add_argument(
        "--vipdoc-dir",
        default="/home/onai/.local/share/tdxcfv/drive_c/tc/vipdoc",
        help="通达信 vipdoc 目录路径",
    )
    parser.add_argument(
        "--market",
        default="a",
        choices=["a", "all", "sh", "sz", "bj"],
        help="市场范围（默认 a=沪深北，all 等同 a）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际写入缓存（默认 dry-run，只体检不改库）",
    )
    parser.add_argument(
        "--tickers",
        default="",
        help='只处理指定股票，逗号分隔，如 "sh.600000,sz.000001,bj.430001"',
    )
    args = parser.parse_args()

    only = [t.strip() for t in args.tickers.split(",") if t.strip()] or None
    stats = import_tdx_day(
        vipdoc_dir=Path(args.vipdoc_dir),
        market=args.market,
        apply=args.apply,
        tickers=only,
    )

    mode = "写入" if args.apply else "体检（dry-run）"
    logger.info(
        f"{mode}完成：导入 {stats['imported']} 只，跳过 {stats['skipped']} 只，失败 {stats['failed']} 只"
    )
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
