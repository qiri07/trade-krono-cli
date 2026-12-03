"""double_ma 选股 — CLI 入口。

命令行入口：--lite 轻量模式（MA+PE+MACD），默认完整模式（+ROE+净利润）。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from loguru import logger

from scripts._utils import expected_trading_day
from scripts.double_ma.screener import run_full, run_lite


def _push_feishu(date_str: str, results: list[dict[str, object]]) -> None:
    """飞书汇总推送。"""
    from scripts.feishu_utils import push_feishu

    lines = [f"📈 **{date_str} 双均线金叉选股**\n"]
    lines.append(
        f"共 **{len(results)}** 只符合条件"
        f"（日+周 MA5>MA13 + PE∈(0,30) + MACD>0 + ROE>10% + 净利润>1亿）"
    )
    lines.append("")
    for r in results[:30]:
        pe = r.get("pe_ttm")
        pe_str = f"{pe:.1f}" if isinstance(pe, (int, float)) else "N/A"
        roe = r.get("roe")
        roe_str = f"{roe:.1f}%" if isinstance(roe, (int, float)) else "N/A"
        profit = r.get("net_profit_yi")
        profit_str = f"{profit:.1f}亿" if isinstance(profit, (int, float)) else "N/A"
        lines.append(
            f"  {str(r.get('ticker', ''))} {str(r.get('name', ''))[:8]:<8} "
            f"PE={pe_str} ROE={roe_str} 利润={profit_str}"
        )
    if len(results) > 30:
        lines.append(f"  ... 共 {len(results)} 只")
    ok = push_feishu("text", content="\n".join(lines), title=f"{date_str} 双均线金叉选股")
    logger.info(f"{'✅' if ok else '❌'} 飞书汇总推送{'成功' if ok else '失败'}")


def main() -> None:
    """命令行入口：--lite 轻量模式（MA+PE+MACD），默认完整模式（+ROE+净利润）。"""
    parser = argparse.ArgumentParser(description="双均线金叉筛选器（统一版）")
    parser.add_argument(
        "--lite",
        action="store_true",
        help="轻量模式：仅 MA+PE+MACD 技术分析（默认完整模式含 ROE+净利润）",
    )
    parser.add_argument(
        "--date",
        default=expected_trading_day(),
        help="分析日期 YYYY-MM-DD，用作结果文件命名（默认最近交易日）",
    )
    parser.add_argument(
        "--push",
        type=int,
        default=1,
        help="是否飞书推送（1=是 0=否，默认 1）",
    )
    args = parser.parse_args()

    date_tag = args.date
    output_dir = Path("outputs/results")
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.lite:
        output_file = output_dir / f"double_ma_golden_cross_pe_macd_{date_tag}.json"
        logger.info("轻量模式：仅 MA+PE+MACD 技术分析筛选")
        results = run_lite(output_file)
        print(f"RESULT_FILE={output_file}")
        print(f"COUNT={len(results)}")
        if args.push:
            _push_feishu(date_tag, results)
        return

    phase1_file = output_dir / f"double_ma_golden_cross_pe_macd_{date_tag}.json"
    output_file = output_dir / f"double_ma_golden_cross_{date_tag}.json"
    results = run_full(output_file, phase1_file)
    print(f"RESULT_FILE={output_file}")
    print(f"COUNT={len(results)}")
    if args.push:
        _push_feishu(date_tag, results)


if __name__ == "__main__":
    main()
