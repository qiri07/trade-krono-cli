#!/usr/bin/env python3
"""MACD+均线 A 股筛选器 CLI 入口（第 10 步）。

筛选条件：
  - 日 MA5 > MA13
  - 日 MACD DIF > 0（0 轴之上）
  - 剔除 ST 股
  - 剔除小市值（总市值 < 50 亿）
  - 剔除 PE 异常（PE_TTM ≤ 0 或 ≥ 30）
  - 排除北交所 / 港股 / ETF

逻辑已下沉至 scripts._utils.macd_ma_screener 包，本文件仅保留 CLI 参数解析与入口。

用法：
  uv run python scripts/macd_ma_screener.py                      # 默认今日
  uv run python scripts/macd_ma_screener.py --date 2026-10-27    # 指定日期
  uv run python scripts/macd_ma_screener.py --push 0             # 跳过飞书推送

输出：outputs/results/macd_ma_screener_{YYYYMMDD}.json
结果被 scripts/combined_stock_analysis.py 作为 "macd_ma" 来源线汇集进第 9 步交集。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import MIN_MARKET_CAP_YI
from scripts._utils.macd_ma_screener import run


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="MACD+均线 A 股筛选器（第 10 步）")
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--push", type=int, default=1, help="是否飞书推送（1=是 0=否）")
    parser.add_argument(
        "--min-cap",
        type=float,
        default=MIN_MARKET_CAP_YI,
        help=f"最小市值（亿元，默认 {MIN_MARKET_CAP_YI:g}）",
    )
    parser.add_argument("--top", type=int, default=0, help="只输出前N只（0=全部）")
    args = parser.parse_args()

    # 从 _core_helpers 统一加载 .env（与其他脚本保持一致；异常直接抛出，
    # 避免 try/except 静默吞掉导致 HITHINK_FINANCE_API_KEY 等变量未加载）
    from trade_krono_cli.cli_commands._core_helpers import _load_env

    _load_env()

    results = run(
        date_str=args.date,
        push=args.push,
        min_cap_yi=args.min_cap,
        top_n=args.top,
    )
    logger.info(f"RESULT_COUNT={len(results)}")


if __name__ == "__main__":
    main()
