#!/usr/bin/env python3
"""巴菲特六闸门筛选 + 逐只技术分析与飞书推送（统一版，shim，向后兼容）。

完整流程：
  1. 运行同花顺巴菲特六闸门并行筛选（20并发）
  2. 写入结果文件 + 更新动态白名单
  3. 对每只通过股票逐一做技术分析
  4. 统一走 feishu_cli.py 推送：筛选汇总 → 逐只分析 → 最终摘要

命令行用法：
  # 一键运行筛选+分析+推送
  uv run python scripts/buffett_daily.py

  # 指定日期
  uv run python scripts/buffett_daily.py --date 2026-10-15

  # 跳过筛选（使用已有结果文件）
  uv run python scripts/buffett_daily.py --result-file outputs/results/buffett_screen_20261015.txt

  # 仅推送（不重新筛选，分析已有结果）
  uv run python scripts/buffett_daily.py --skip-screen

飞书推送说明：
  所有消息统一调用 scripts/feishu_cli.py，保证通知格式一致。
  子命令：buffett（汇总） / text（逐只） / daily（最终摘要）

纯逻辑已拆分到 `scripts._utils.buffett_daily` 包，本模块仅做名称重新导出
并保留 CLI 入口 main()。
"""

from __future__ import annotations

from scripts._utils.buffett_daily import (  # noqa: F401
    _DYNAMIC_WHITELIST_NAME,
    _normalize_ticker,
    _parse_passing_stocks,
    _parse_total_screened,
    _push_final_summary,
    _push_stock_analysis,
    _run_full_screen,
    _ticker_to_code,
    _write_dynamic_whitelist,
    _write_dynamic_whitelist_from_codes,
    run,
)

__all__ = [
    "_DYNAMIC_WHITELIST_NAME",
    "_normalize_ticker",
    "_parse_passing_stocks",
    "_parse_total_screened",
    "_push_final_summary",
    "_push_stock_analysis",
    "_run_full_screen",
    "_ticker_to_code",
    "_write_dynamic_whitelist",
    "_write_dynamic_whitelist_from_codes",
    "run",
]


def main() -> None:
    """命令行入口。"""
    import argparse

    parser = argparse.ArgumentParser(
        description="巴菲特筛选 + 逐只技术分析与飞书推送（统一版）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD（默认今天）")
    parser.add_argument(
        "--result-file",
        default=None,
        help="指定筛选结果文件路径（跳过筛选步骤）",
    )
    parser.add_argument(
        "--skip-screen",
        action="store_true",
        help="跳过筛选，直接使用已有结果文件",
    )
    args = parser.parse_args()

    run(
        buffett_result_file=args.result_file,
        date_str=args.date,
        skip_screen=args.skip_screen,
    )


if __name__ == "__main__":
    main()
