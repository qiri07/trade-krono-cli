#!/usr/bin/env python3
"""批量对白名单股票执行 TA 分析，汇总结果统一推送飞书。

用法：
    uv run python scripts/batch_ta_whitelist.py [--date YYYY-MM-DD]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import normalize_ticker_key
from scripts.daily_analysis.names import _get_stock_name as _da_get_stock_name
from scripts.feishu_utils import push_feishu
from trade_krono_cli.cli_commands._core_helpers import _load_env
from trade_krono_cli.config import get_settings
from trade_krono_cli.pipeline import QuantPipeline
from trade_krono_cli.pipeline_config import PipelineConfig
from trade_krono_cli.ta_runner.models import StockAnalysisResult


def _load_whitelist() -> list[str]:
    """从配置加载白名单股票（仅 A 股，剔除港股/北交所）。"""
    settings = get_settings()
    raw_list = settings.daily_analysis_whitelist.strip()
    if not raw_list:
        raw_list = settings.sync_whitelist.strip()

    tickers: list[str] = []
    seen: set[str] = set()
    for code in raw_list.split(","):
        code = code.strip()
        if not code:
            continue
        normalized = normalize_ticker_key(code)
        # 仅保留 A 股（sh./sz.）
        if normalized.startswith(("sh.", "sz.")) and normalized not in seen:
            seen.add(normalized)
            tickers.append(normalized)

    logger.info(f"📋 白名单加载完成（仅 A 股）: {len(tickers)} 只")
    return tickers


def _get_stock_name(ticker: str) -> str:
    return _da_get_stock_name(ticker)


def _build_summary_card(results: list[StockAnalysisResult], date: str) -> str:
    """构建汇总飞书卡片文本。"""
    # 统计
    total = len(results)
    success = sum(1 for r in results if r.error is None)
    failed = total - success

    # 按信号分组
    from collections import defaultdict
    signal_groups: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
    for r in results:
        if r.error:
            continue
        name = _get_stock_name(r.ticker)
        signal = r.signal or "HOLD"
        confidence = (
            r.investment_decision.confidence
            if r.investment_decision is not None
            else (r.confidence or 0.0)
        )
        signal_groups[signal].append((r.ticker, name, confidence))

    # 信号排序
    signal_order = ["BUY", "OVERWEIGHT", "HOLD", "SELL"]
    signal_emoji = {"BUY": "🟢", "OVERWEIGHT": "🟢", "HOLD": "🟡", "SELL": "🔴"}

    lines: list[str] = [
        f"**📊 {date} 白名单 TA 分析汇总**",
        f"总计: {total} 只 | 成功: {success} | 失败: {failed}",
        "",
    ]

    for signal in signal_order:
        if signal not in signal_groups:
            continue
        stocks = signal_groups[signal]
        emoji = signal_emoji.get(signal, "⚪")
        lines.append(f"{emoji} **{signal}** ({len(stocks)} 只):")
        for ticker, name, conf in stocks:
            lines.append(f"  • {ticker} {name} | 置信度: {conf:.0f}%")
        lines.append("")

    # 失败列表
    failed_list = [(r.ticker, r.error) for r in results if r.error]
    if failed_list:
        lines.append("❌ **失败列表**:")
        for ticker, err in failed_list:
            name = _get_stock_name(ticker)
            lines.append(f"  • {ticker} {name}: {err[:80]}")

    return "\n".join(lines)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="批量白名单 TA 分析 + 汇总推送")
    parser.add_argument("--date", default=time.strftime("%Y-%m-%d"), help="分析日期")
    args = parser.parse_args()

    _load_env()

    tickers = _load_whitelist()
    if not tickers:
        logger.error("❌ 白名单为空")
        sys.exit(1)

    logger.info(f"🚀 开始批量 TA 分析 | {len(tickers)} 只 | date={args.date}")

    # 逐只分析（串行，避免限流）
    pipeline = QuantPipeline(config=PipelineConfig.default())
    results: list[StockAnalysisResult] = []

    for i, ticker in enumerate(tickers, 1):
        logger.info(f"🔍 [{i}/{len(tickers)}] 分析 {ticker} ...")
        try:
            result = pipeline.run_ta_only([ticker], args.date)
            results.extend(result)
            logger.info(f"  ✅ {ticker}: {result[0].signal if result else 'FAILED'}")
        except Exception as e:
            logger.error(f"  ❌ {ticker}: {e}")
            # 构造失败结果
            from trade_krono_cli.ta_runner.models import StockAnalysisResult
            failed_result = StockAnalysisResult(ticker=ticker, date=args.date)
            failed_result.error = str(e)
            results.append(failed_result)

        # 间隔 3 秒避免限流
        if i < len(tickers):
            time.sleep(3)

    # 汇总推送飞书
    card = _build_summary_card(results, args.date)
    logger.info("📤 推送汇总飞书...")
    ok = push_feishu("text", content=card, title=f"{args.date} 白名单 TA 分析汇总")
    if ok:
        logger.info("✅ 汇总飞书推送成功")
    else:
        logger.error("❌ 汇总飞书推送失败")
        sys.exit(1)


if __name__ == "__main__":
    main()
