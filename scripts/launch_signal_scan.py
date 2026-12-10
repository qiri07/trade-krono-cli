#!/usr/bin/env python3
"""scripts/launch_signal_scan.py — 大行情启动信号扫描器（CLI 入口）。

融合五大模型（文心一言 / 腾讯元宝 / DeepSeek / 通义千问 / 智谱 ChatGLM）
对“大行情启动前夕”量能与价格特征的结论，对全市场（或指定股票池）
逐只计算启动信号，落盘 JSON 并可选飞书推送。

信号逻辑（四维打分 + Kill-Switch 一票否决）：
  1. 蓄势质量（30 分）：均线粘合、波动率收缩、蓄势缩量
  2. 点火强度（25 分）：突破幅度、VR 倍数、换手率、K 线形态
  3. 确认质量（30 分，权重最高）：站稳突破位、回踩缩量、量能中枢上移、均线多头
  4. 环境与逻辑（15 分）：板块共振、大盘趋势

Kill-Switch（任一触发即 signal=False）：
  - 突破后 3 日内跌回突破位
  - 回踩放量而非缩量
  - 突破次日量能萎缩至均量线下
  - 换手率暴增而价格滞涨

核心逻辑已拆分至 scripts/_utils/launch_signal_scan/ 包；本文件仅保留
argparse CLI 与 main() 入口，保持 `uv run python scripts/launch_signal_scan.py`
的调用方式不变。

用法：
  uv run python scripts/launch_signal_scan.py
  uv run python scripts/launch_signal_scan.py --date 2026-11-26 --tickers "600519,000858"
  uv run python scripts/launch_signal_scan.py --min-score 70 --vr-min 1.5 --vr-max 3.0
  uv run python scripts/launch_signal_scan.py --no-push            # 仅落盘，不推飞书
  uv run python scripts/launch_signal_scan.py --push 1 --per-stock-push 0
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import expected_trading_day
from scripts._utils.launch_signal_scan import run_scan


def _load_env() -> None:
    """加载 .env 环境变量（轻量版，复用 cli_commands.core._load_env）。"""
    from trade_krono_cli.cli_commands.core import _load_env as _le  # noqa: PLC0415

    _le()


def main() -> None:
    """CLI 入口。"""
    parser = argparse.ArgumentParser(description="大行情启动信号扫描器")
    parser.add_argument(
        "--date",
        default=expected_trading_day(),
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    parser.add_argument(
        "--tickers",
        default=None,
        help="指定股票池（逗号分隔 6 位裸代码或带前缀 ticker），缺省扫描全市场",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=60.0,
        help="信号触发最低得分（默认 60）",
    )
    parser.add_argument(
        "--vr-min",
        type=float,
        default=1.5,
        help="VR 最小阈值（默认 1.5）",
    )
    parser.add_argument(
        "--vr-max",
        type=float,
        default=3.0,
        help="VR 最大阈值（默认 3.0，超过视为极端放量扣分）",
    )
    parser.add_argument(
        "--push",
        type=int,
        default=0,
        help="是否飞书推送汇总卡片（1=是，0=否，默认 0；测试阶段请用 --no-push）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="显式禁用飞书推送（等价于 --push 0）",
    )
    parser.add_argument(
        "--per-stock-push",
        type=int,
        default=0,
        help="是否逐只推送飞书（1=是，0=否，默认 0）",
    )
    parser.add_argument(
        "--per-stock-limit",
        type=int,
        default=10,
        help="逐只推送上限（默认 10；<=0 表示不限）",
    )
    parser.add_argument(
        "--include-etf",
        action="store_true",
        help="将 ETF 也纳入扫描（默认剔除 ETF，仅 A 股）",
    )
    parser.add_argument(
        "--auto-tune",
        action="store_true",
        help="启用自动调参：首轮无信号时放宽阈值重跑，直至出现信号或达上限（等价于 --tune-mode auto）",
    )
    parser.add_argument(
        "--tune-mode",
        choices=["none", "auto", "grid"],
        default="none",
        help="调参模式：none=单轮（默认），auto=首轮无信号则放宽，grid=多组参数网格测试，挖掘更多可能启动股票",
    )
    parser.add_argument(
        "--tune-groups",
        type=int,
        default=None,
        help="grid 模式下测试的参数组数（默认全部预设组，共 5 组）",
    )
    args = parser.parse_args()

    _load_env()

    push_enabled = args.push == 1 and not args.no_push
    per_stock_enabled = args.per_stock_push == 1

    tickers: list[str] | None = None
    if args.tickers:
        raw = [t.strip() for t in args.tickers.split(",") if t.strip()]
        norm: list[str] = []
        for t in raw:
            if len(t) == 6 and t.isdigit():
                norm.append(t)
            else:
                norm.append(t)
        tickers = norm

    run_scan(
        date_str=args.date,
        tickers=tickers,
        min_score=args.min_score,
        vr_min=args.vr_min,
        vr_max=args.vr_max,
        push=push_enabled,
        per_stock_push=per_stock_enabled,
        per_stock_limit=args.per_stock_limit,
        exclude_etf=not args.include_etf,
        auto_tune=args.auto_tune,
        tune_mode=args.tune_mode,
        tune_groups=args.tune_groups,
    )


if __name__ == "__main__":
    main()
