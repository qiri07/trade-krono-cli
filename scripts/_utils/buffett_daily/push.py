"""scripts._utils.buffett_daily.push — 飞书推送（单只分析卡片 + 最终汇总）。"""

from __future__ import annotations

from scripts._utils.buffett_daily.parsing import _ticker_to_code  # noqa: E402
from scripts.feishu_utils import push_feishu as _push_via_feishu_cli


def _push_stock_analysis(
    ticker_code: str,
    name: str,
    result: dict,
    date_str: str,
) -> None:
    """推送单只股票技术分析结果至飞书。

    Parameters
    ----------
    ticker_code : str
        股票代码（6位数字）
    name : str
        股票名称
    result : dict
        analyze_stock 返回的分析结果
    date_str : str
        日期 YYYY-MM-DD
    """
    score = result.get("score", 0.0)
    emoji = "🟢" if score >= 65 else ("🟡" if score >= 45 else "🔴")
    action = "BUY" if score >= 65 else ("HOLD" if score >= 45 else "SELL")

    card = (
        f"**📊 {date_str} · {ticker_code} {name}**\n"
        f"🏆 巴菲特五闸门通过股\n"
        f"{emoji} **技术分：{score:.1f}**（{action}）\n"
        f"收盘价：{result.get('close', '?')}  今日涨跌：{result.get('change', 0):+.2f}%\n"
        f"趋势：{result['trend']}　均线信号：{result['ma_signal']}　量能信号：{result['vol_signal']}\n"
        f"MA5={result.get('ma5', '?')}　MA10={result.get('ma10', '?')}　MA20={result.get('ma20', '?')}"
    )

    _push_via_feishu_cli(
        "text",
        content=card,
        title=f"{ticker_code} {name} · 技术面分析",
    )


def _push_final_summary(
    results: list[dict],
    passing: list[tuple[str, str]],
    date_str: str,
    ok_count: int,
    fail_count: int,
) -> None:
    """推送最终汇总摘要至飞书。

    Parameters
    ----------
    results : list[dict]
        逐只技术分析结果列表
    passing : list[tuple[str, str]]
        筛选通过的股票 [(code, name), ...]
    date_str : str
        日期 YYYY-MM-DD
    ok_count : int
        有数据的股票数
    fail_count : int
        无数据的股票数
    """
    ok_results = [r for r in results if r["status"] == "ok"]
    buy_signals = [r for r in ok_results if r["score"] >= 65]
    hold_signals = [r for r in ok_results if 45 <= r["score"] < 65]
    sell_signals = [r for r in ok_results if r["score"] < 45]

    top3_sorted = sorted(ok_results, key=lambda x: x["score"], reverse=True)[:3]
    top3_str = (
        "  ".join(
            f"{_ticker_to_code(r['ticker'])}.{r['name']}:{'BUY' if r['score'] >= 65 else 'HOLD'} {r['score']}分"
            for r in top3_sorted
        )
        or "无"
    )

    summary_lines = [
        f"**📊 {date_str} 巴菲特筛选股技术面汇总**\n",
        f"筛选通过 {ok_count} 只有数据 · BUY {len(buy_signals)} 只 · HOLD {len(hold_signals)} 只 · SELL {len(sell_signals)} 只"
        f"{'，' + str(fail_count) + ' 只无数据' if fail_count > 0 else ''}\n\n",
    ]
    for r in sorted(ok_results, key=lambda x: x["score"], reverse=True):
        emoji = "🔴" if r["score"] >= 65 else ("🟡" if r["score"] >= 45 else "⚪")
        summary_lines.append(
            f"• {emoji} **{r['ticker']} {r['name']}**  分={r['score']:.1f}  趋势={r['trend']}  "
            f"均线={r['ma_signal']}  量能={r['vol_signal']}  今日={r['change']:+.2f}%"
        )
    if fail_count > 0:
        no_data = [r for r in results if r["status"] != "ok"]
        summary_lines.append(f"\n⚠️ 无数据：{', '.join(r['ticker'] for r in no_data)}")

    content = "\n".join(summary_lines)

    _push_via_feishu_cli(
        "daily",
        status="success",
        date=date_str,
        tickers=",".join(p[0] for p in passing),
        top3=top3_str,
        run_url="",
        content=content,
    )
