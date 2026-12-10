"""combined_stock_markdown 命令行入口。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts._utils.combined_stock_markdown.report import write_markdown_report
from trade_krono_cli.config import get_settings


def main() -> None:
    """CLI：从已有 JSON 生成 Markdown 报告。"""
    parser = argparse.ArgumentParser(description="综合选股 Markdown 报告生成")
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD")
    parser.add_argument("--json", default=None, help="汇总 JSON 路径（优先于 --date）")
    parser.add_argument("--out", default=None, help="输出目录（默认 results_dir）")
    parser.add_argument(
        "--top-radar", type=int, default=5, help="雷达图展示前 N 只（默认 5）"
    )
    args = parser.parse_args()

    results_dir = Path(get_settings().results_dir)
    json_path = Path(args.json) if args.json else None
    if json_path is None:
        if not args.date:
            parser.error("必须提供 --date 或 --json")
        json_path = results_dir / f"combined_intersection_{args.date.replace('-', '')}.json"

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    out_path = write_markdown_report(
        payload, Path(args.out) if args.out else results_dir, top_radar=args.top_radar
    )
    print(f"✅ 完成: {out_path}")


if __name__ == "__main__":
    main()
