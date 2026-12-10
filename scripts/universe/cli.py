"""scripts.universe.cli — 股票池构建命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import expected_trading_day

from .constants import DEFAULT_MIN_MARKET_CAP_YI, MAX_STALE_CALENDAR_DAYS
from .models import UniverseRules
from .snapshot import build_universe, save_universe


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="全市场统一前置股票池过滤（A股）")
    parser.add_argument(
        "--date", default=None, help="分析日期 YYYY-MM-DD（默认最近交易日）"
    )
    parser.add_argument(
        "--min-market-cap",
        type=float,
        default=DEFAULT_MIN_MARKET_CAP_YI,
        help=f"最小总市值（亿元，默认 {DEFAULT_MIN_MARKET_CAP_YI:g}）",
    )
    parser.add_argument(
        "--max-stale-days",
        type=int,
        default=MAX_STALE_CALENDAR_DAYS,
        help=f"最新 K 线允许滞后的自然日数（默认 {MAX_STALE_CALENDAR_DAYS}）",
    )
    parser.add_argument(
        "--require-market-cap",
        action="store_true",
        help="市值缺失时直接剔除（默认仅计数、不剔除）",
    )
    parser.add_argument(
        "--disable-industry-screen",
        action="store_false",
        dest="enable_industry_screen",
        help="禁用分行业财务筛选（默认已启用）",
    )
    parser.add_argument(
        "--no-save", action="store_true", help="只打印结果，不写快照文件"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """命令行入口：构建并保存前置股票池快照。"""
    args = parse_args(argv)
    date_str = args.date or expected_trading_day()
    rules = UniverseRules(
        min_market_cap_yi=args.min_market_cap,
        max_stale_calendar_days=args.max_stale_days,
        require_market_cap=args.require_market_cap,
        enable_industry_screen=args.enable_industry_screen,
    )

    logger.info(f"🚦 构建前置股票池，日期={date_str}，市值下限={rules.min_market_cap_yi:g}亿")
    snapshot = build_universe(date_str, rules=rules)
    if not snapshot["universe"]:
        logger.error("❌ 股票池为空，请检查 K 线缓存与行情源")
        return 1
    if not args.no_save:
        save_universe(snapshot)
    return 0


if __name__ == "__main__":
    sys.exit(main())
