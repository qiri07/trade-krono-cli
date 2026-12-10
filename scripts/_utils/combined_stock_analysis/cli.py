"""scripts._utils.combined_stock_analysis.cli — 命令行参数解析。

从 combined_stock_analysis.py 拆分，仅负责 argparse 参数定义。
"""

from __future__ import annotations

import argparse

from scripts._utils import expected_trading_day


def build_parser() -> argparse.ArgumentParser:
    """构建综合选股分析的 CLI 参数解析器。"""
    parser = argparse.ArgumentParser(description="综合选股多因子共振分析 + 飞书推送")
    parser.add_argument(
        "--date",
        default=expected_trading_day(),
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=0.25,
        help="最低共振综合分（0-1，默认 0.25）",
    )
    parser.add_argument(
        "--min-clusters",
        type=int,
        default=2,
        help="最少命中因子簇数（默认 2）",
    )
    parser.add_argument(
        "--min-sources",
        type=int,
        default=4,
        help="最少命中选股线数（传统交集模式，默认 4）",
    )
    parser.add_argument(
        "--a-stock-screen",
        type=int,
        default=1,
        help="是否对候选做 A股 筛选硬过滤（1=是，0=否；默认 1）",
    )
    parser.add_argument(
        "--max-analyze",
        type=int,
        default=60,
        help="最多对前 N 只做技术分析（默认 60）",
    )
    parser.add_argument(
        "--push",
        type=int,
        default=1,
        help="是否飞书推送（1=是，0=否，默认 1）",
    )
    parser.add_argument(
        "--per-stock-push",
        type=int,
        default=1,
        help="是否逐只推送飞书（1=是，0=否；默认 1）",
    )
    parser.add_argument(
        "--per-stock-limit",
        type=int,
        default=10,
        help="逐只推送最多前 N 只（默认 10；<=0 表示不限）",
    )
    parser.add_argument(
        "--kronos",
        type=int,
        default=0,
        help="对候选跑 Kronos 预测（1=是，0=否，默认 0）",
    )
    parser.add_argument(
        "--backtest",
        type=int,
        default=0,
        help="对候选做历史信号回测（1=是，0=否，默认 0）",
    )
    parser.add_argument(
        "--backtest-days",
        type=int,
        default=90,
        help="回测信号回溯窗口（天，默认 90）",
    )
    parser.add_argument(
        "--backtest-horizon",
        type=int,
        default=5,
        help="回测持仓周期（交易日，默认 5）",
    )
    parser.add_argument(
        "--filter-mode",
        type=str,
        default="union",
        choices=["resonance", "legacy", "union", "intersection"],
        help="过滤模式：resonance=仅共振过滤，legacy=仅传统交集，union=两者并集，intersection=两者取交（默认 union）",
    )
    parser.add_argument(
        "--strict",
        type=int,
        default=0,
        help="严格模式：依赖文件缺失时直接失败（1=是，0=仅告警，默认 0）",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="仅重放已有汇总：收集来源集合 → 交集 → 卡片，不跑共振/技术/AI/Kronos/回测/研究库",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="卡片文本输出路径（仅 --replay 生效；默认 outputs/results/combined_report_<YYYYMMDD>.txt）",
    )
    parser.add_argument(
        "--detail-json",
        default=None,
        help="analyzed 明细 JSON 路径（仅 --replay 生效；默认 outputs/results/combined_intersection_<YYYYMMDD>.json）",
    )
    return parser


__all__ = [
    "build_parser",
]
