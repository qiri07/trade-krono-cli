from __future__ import annotations

import argparse
from dataclasses import asdict

from loguru import logger

from .orchestrator import analyze_whitelist
from .push import push_alerts
from .report import build_report
from .state import _diff_state, _load_previous_state, _save_state


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="白名单异常监控与告警")
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD，缺省不截断 K 线")
    parser.add_argument(
        "--tickers",
        default=None,
        help="股票代码（逗号分隔），缺省使用合并白名单（静态+巴菲特动态）",
    )
    parser.add_argument(
        "--no-cash-flow",
        action="store_true",
        help="不查询实时现金流（跳过条件3，避免调用外部接口）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送飞书，仅输出报告",
    )
    args = parser.parse_args()

    results = analyze_whitelist(
        tickers_str=args.tickers,
        date_str=args.date,
        check_cash_flow=not args.no_cash_flow,
    )

    # 与上次状态对比，标记新增/已恢复
    previous = _load_previous_state()
    current_serializable = {t: asdict(r) for t, r in results.items()}
    changes = _diff_state(current_serializable, previous)

    # 把 change 标记写回 StockAlert（供报告与推送使用）
    for ticker, change in changes.items():
        if ticker in results:
            results[ticker].change = change

    # 保存本次状态，供下次对比
    _save_state(current_serializable)

    # 输出报告
    report = build_report(results)
    logger.info(report)

    # 推送飞书
    if not args.no_push:
        ok = push_alerts(results)
        if ok:
            logger.info("✅ 飞书告警推送成功")
        else:
            logger.warning("⚠️ 飞书告警推送失败（可能未配置 Webhook）")
