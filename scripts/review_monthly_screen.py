#!/usr/bin/env python3
"""近1月上榜次数 Top 10 回顾分析。

读取近 N 天的 combined_intersection_YYYYMMDD.json 汇总文件，统计每只股票
在区间内的上榜次数，输出上榜次数 Top 10，并将分析结果推送飞书。

作为“今日流程 股票汇集”之后的回顾步骤：依赖 combined step，在 combined
产出当日汇总后，回溯近1个月所有汇总文件，找出持续上榜的强势股票。

用法：
  uv run python scripts/review_monthly_screen.py
  uv run python scripts/review_monthly_screen.py --date 2026-12-02 --days 30 --top-n 10 --push 1
  uv run python scripts/review_monthly_screen.py --push 0   # 仅生成分析，不推送飞书
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any  # info 字典值类型混合（str/int/list/set），内部构建后统一转为 list[str]

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import expected_trading_day
from scripts._utils.ticker import normalize_ticker_key
from scripts.daily_analysis.kline import get_kline
from scripts.feishu_utils import push_feishu
from trade_krono_cli.config import get_settings

# 自然日回溯窗口（近1个月，约 30 个自然日；combined_intersection 仅在交易日生成，
# 非交易日文件缺失时自动跳过，统计口径为“有汇总产出的交易日”）。
DEFAULT_REVIEW_DAYS = 30
DEFAULT_TOP_N = 10


def _iter_past_dates(start_date: str, days: int) -> list[str]:
    """生成 start_date 往前推 days 天（含 start_date）的 YYYY-MM-DD 日期列表。"""
    start = date.fromisoformat(start_date)
    return [(start - timedelta(days=i)).isoformat() for i in range(days)]


def _collect_review(
    results_dir: Path,
    dates: list[str],
) -> tuple[dict[str, dict[str, Any]], int]:
    """统计近 N 天内每只股票的上榜次数、首次/最近上榜日期、命中来源。

    遍历 dates 中每日的 combined_intersection_YYYYMMDD.json，缺失或损坏的
    文件自动跳过，不阻断统计。

    Returns:
        (以股票代码为 key 的信息字典, 有汇总产出的交易日数)
        每值包含 code/name/count/first_date/last_date/sources。
    """
    counts: Counter[str] = Counter()
    info: dict[str, dict[str, Any]] = {}
    trading_days_with_data = 0

    for d in dates:
        dc = d.replace("-", "")
        json_file = results_dir / f"combined_intersection_{dc}.json"
        if not json_file.exists():
            continue
        try:
            payload = json.loads(json_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(f"⚠️  跳过损坏的汇总文件 {json_file}: {e}")
            continue
        analyzed = payload.get("analyzed")
        if not isinstance(analyzed, list):
            continue
        trading_days_with_data += 1
        for entry in analyzed:
            code = entry.get("code")
            if not code:
                continue
            counts[code] += 1
            if code not in info:
                info[code] = {
                    "code": code,
                    "name": entry.get("name") or "",
                    "first_date": d,
                    "last_date": d,
                    "sources": set(),
                }
            # 维护首次/最近上榜日期（字符串 ISO 格式可直接比较大小）
            if d < info[code]["first_date"]:
                info[code]["first_date"] = d
            if d > info[code]["last_date"]:
                info[code]["last_date"] = d
            sources = entry.get("sources")
            if isinstance(sources, list):
                info[code]["sources"].update(sources)

    # 聚合计数并把 sources set 转为 sorted list（便于 JSON 序列化与展示）
    for code, cnt in counts.items():
        entry = info.setdefault(code, {})
        entry["count"] = cnt
        entry["sources"] = sorted(entry.get("sources", set()))

    return info, trading_days_with_data


def _build_top10(
    review: dict[str, dict[str, Any]],
    top_n: int,
) -> list[dict[str, Any]]:
    """按上榜次数降序、代码升序取 Top N。"""
    ranked = sorted(
        review.values(),
        key=lambda e: (-e["count"], e["code"]),
    )
    return ranked[:top_n]


def _build_recent_top(
    review: dict[str, dict[str, Any]],
    dates: list[str],
    top_n: int = 5,
) -> list[dict[str, Any]]:
    """按最后出现时间倒序取“新上榜”Top N。

    “新上榜”定义为：该股票在统计区间的**倒数5个自然日内首次出现**，
    即 ``first_date``（首次上榜日期）落在 ``dates[:5]`` 范围内，说明
    前25天未出现过，是近期新进入名单的股票。不按出现次数统计，
    仅按最后出现日期（``last_date``）倒序排列，取前 N 只。

    如果倒数5天内无任何新上榜股票，返回空列表，由调用方提示“0支”。
    """
    # dates[0] 为最新日期，dates[-1] 为最旧日期；倒数5天 = dates[:5]
    last_5_days = set(dates[:top_n]) if len(dates) >= top_n else set(dates)

    eligible = [
        e for e in review.values()
        if e["first_date"] in last_5_days
    ]

    # 单轮排序：按 last_date 降序；同 last_date 时按 code 升序（tuple key 保证稳定）
    ranked = sorted(eligible, key=lambda e: (-int(e["last_date"].replace("-", "")), e["code"]))
    return ranked[:top_n]


def _compute_ticker_change_pct(
    ticker: str,
    end_date: str,
    days: int = 30,
) -> tuple[float | None, str]:
    """计算该股票近 days 个自然日的涨幅百分比。

    优先使用未复权价格（adjustflag="0"），缓存无未复权数据时回退到复权价格（adjustflag="1"）。
    返回 (涨幅百分比, 数据来源标记："未复权" | "复权" | "无数据")。
    """
    # 回溯 days+5 天：combined_intersection 仅在交易日生成，自然日区间内包含周末/节假日，
    # 多取几天可确保能命中足够的交易日 K 线用于涨幅计算。
    start = (date.fromisoformat(end_date) - timedelta(days=days + 5)).strftime("%Y-%m-%d")
    ticker = normalize_ticker_key(ticker)

    # 优先未复权，反映真实交易涨幅；缓存无未复权数据时回退到复权
    df = get_kline(ticker, start=start, end=end_date, adjustflag="0")
    source = "未复权"
    if df is None or df.empty:
        df = get_kline(ticker, start=start, end=end_date, adjustflag="1")
        source = "复权"
    if df is None or df.empty:
        return None, "无数据"
    ts_col = "timestamps" if "timestamps" in df.columns else "date"
    df = df.sort_values(ts_col).reset_index(drop=True)
    closes = df["close"].astype(float)
    if len(closes) < 2:
        return None, source
    base = float(closes.iloc[0])
    latest = float(closes.iloc[-1])
    if base == 0:
        return None, source
    return round((latest - base) / base * 100.0, 2), source


def _render_markdown(
    top10: list[dict[str, Any]],
    recent_top: list[dict[str, Any]],
    start_date: str,
    end_date: str,
    trading_days_with_data: int,
    total_unique: int,
    avg_change: float | None,
    median_change: float | None,
    max_change: float | None,
    min_change: float | None,
    pos_count: int,
    neg_count: int,
    changes_count: int,
    total_count: int,
) -> str:
    """渲染飞书卡片 Markdown 内容。"""
    lines: list[str] = []
    lines.append("📊 **近1月上榜次数 Top 10 回顾**")
    lines.append(f"统计区间：{start_date} ~ {end_date}（近30自然日）")
    lines.append(f"有汇总产出的交易日：{trading_days_with_data} 个；去重上榜股票：{total_unique} 只")
    lines.append("")
    if not top10:
        lines.append("区间内无上榜股票（可能均为非交易日或汇总文件缺失）。")
        return "\n".join(lines)
    lines.append(
        "| 排名 | 代码 | 名称 | 上榜次数 | 近1月涨幅 | 首次上榜 | 最近上榜 | 命中来源 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|")
    for idx, e in enumerate(top10, 1):
        sources = ",".join(e["sources"]) if e["sources"] else "—"
        change = e.get("change_pct")
        src = e.get("change_source", "无数据")
        change_str = f"{change:+.2f}% ({src})" if change is not None else "—"
        lines.append(
            f"| {idx} | {e['code']} | {e['name'] or '—'} | {e['count']} | "
            f"{change_str} | {e['first_date']} | {e['last_date']} | {sources} |"
        )
    lines.append("")
    lines.append("📈 **Top 10 近1月涨幅统计**")
    if changes_count > 0:
        lines.append(
            f"平均涨幅：{avg_change:+.2f}%  |  中位数：{median_change:+.2f}%  |  "
            f"最高：{max_change:+.2f}%  |  最低：{min_change:+.2f}%"
        )
        lines.append(
            f"正收益：{pos_count}支  |  负收益：{neg_count}支  |  "
            f"有数据：{changes_count}/{total_count}"
        )
    else:
        lines.append("无可用涨幅数据。")
    lines.append("")
    lines.append("🆕 **新上榜 Top 5（前25日未出现、倒数5日首次出现，按最后出现时间倒序）**")
    if not recent_top:
        lines.append("0支")
    else:
        lines.append("| 排名 | 代码 | 名称 | 最近上榜 | 首次上榜 | 命中来源 |")
        lines.append("|---|---|---|---|---|---|")
        for idx, e in enumerate(recent_top, 1):
            sources = ",".join(e["sources"]) if e["sources"] else "—"
            lines.append(
                f"| {idx} | {e['code']} | {e['name'] or '—'} | "
                f"{e['last_date']} | {e['first_date']} | {sources} |"
            )
    lines.append("")
    lines.append("> 上榜次数越高，表示该股在近1月内被越多选股线/交易日反复选中，")
    lines.append("> 趋势持续性更强；新上榜 Top 5 为前25日未出现、倒数5日首次出现的股票，")
    lines.append("> 按最后出现时间倒序排列，可作为今日汇集股票池的参考信号。")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="近1月上榜次数 Top 10 回顾分析 + 飞书推送"
    )
    parser.add_argument(
        "--date",
        default=expected_trading_day(),
        help="基准日期 YYYY-MM-DD（默认最近交易日），以该日向前回溯",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_REVIEW_DAYS,
        help=f"回溯自然日天数（近1月，默认 {DEFAULT_REVIEW_DAYS}）",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=DEFAULT_TOP_N,
        help=f"输出 Top N（默认 {DEFAULT_TOP_N}）",
    )
    parser.add_argument(
        "--push",
        type=int,
        default=1,
        help="是否飞书推送（1=是，0=否，默认 1）",
    )
    args = parser.parse_args()

    results_dir = Path(get_settings().results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    dates = _iter_past_dates(args.date, args.days)
    review, trading_days_with_data = _collect_review(results_dir, dates)
    top10 = _build_top10(review, args.top_n)
    recent_top = _build_recent_top(review, dates, top_n=5)

    # 为 Top 10 计算近1月涨幅（不看上榜次数，仅基于 K 线收盘价）
    for e in top10:
        change_pct, change_source = _compute_ticker_change_pct(e["code"], args.date, days=args.days)
        e["change_pct"] = change_pct
        e["change_source"] = change_source

    # 近1月涨幅统计
    changes = [e["change_pct"] for e in top10 if e.get("change_pct") is not None]
    if changes:
        avg_change = round(sum(changes) / len(changes), 2)
        median_change = round(statistics.median(changes), 2)
        max_change = round(max(changes), 2)
        min_change = round(min(changes), 2)
        pos_count = sum(1 for c in changes if c > 0)
        neg_count = sum(1 for c in changes if c < 0)
    else:
        avg_change = median_change = max_change = min_change = None
        pos_count = neg_count = 0

    total_unique = len(review)

    top10_str = ", ".join(f"{e['code']}({e['count']}次)" for e in top10) or "无"
    recent_top_str = ", ".join(f"{e['code']}({e['last_date']})" for e in recent_top) or "无"
    avg_str = f"{avg_change:+.2f}%" if avg_change is not None else "—"
    logger.info(
        "📈 近1月回顾完成：区间 {start} ~ {end}，有数据交易日 {days}/{total}，"
        "去重上榜 {unique} 只，Top {top} = {top10}；新上榜 Top5 = {recent}；"
        "近1月平均涨幅 {avg}",
        start=dates[-1],
        end=dates[0],
        days=trading_days_with_data,
        total=args.days,
        unique=total_unique,
        top=args.top_n,
        top10=top10_str,
        recent=recent_top_str,
        avg=avg_str,
    )

    # 打印控制台摘要
    if top10:
        print("\n=== 近1月上榜次数 Top 10 ===")
        print(f"区间：{dates[-1]} ~ {dates[0]}  | 有数据交易日：{trading_days_with_data}/{args.days}")
        print(
            f"{'排名':<4} {'代码':<10} {'名称':<12} {'次数':<4} {'近1月涨幅':<14} "
            f"{'首次上榜':<12} {'最近上榜':<12} {'命中来源'}"
        )
        print("-" * 90)
        for idx, e in enumerate(top10, 1):
            sources = ",".join(e["sources"]) if e["sources"] else "—"
            change = e.get("change_pct")
            src = e.get("change_source", "无数据")
            change_str = f"{change:+.2f}% ({src})" if change is not None else "—"
            print(
                f"{idx:<4} {e['code']:<10} {(e['name'] or '—')[:12]:<12} "
                f"{e['count']:<4} {change_str:<14} {e['first_date']:<12} "
                f"{e['last_date']:<12} {sources}"
            )
    else:
        print("\n=== 近1月上榜次数 Top 10 ===")
        print("区间内无上榜股票。")

    print("\n=== Top 10 近1月涨幅统计 ===")
    if changes:
        print(f"平均涨幅：{avg_change:+.2f}%  |  中位数：{median_change:+.2f}%")
        print(f"最高涨幅：{max_change:+.2f}%  |  最低涨幅：{min_change:+.2f}%")
        print(f"正收益：{pos_count}支  |  负收益：{neg_count}支  |  有数据：{len(changes)}/{len(top10)}")
    else:
        print("无可用涨幅数据。")

    if recent_top:
        print("\n=== 新上榜 Top 5（前25日未出现、倒数5日首次出现，按最后出现时间倒序）===")
        print(f"{'排名':<4} {'代码':<10} {'名称':<12} {'最近上榜':<12} {'首次上榜':<12} {'命中来源'}")
        print("-" * 75)
        for idx, e in enumerate(recent_top, 1):
            sources = ",".join(e["sources"]) if e["sources"] else "—"
            print(
                f"{idx:<4} {e['code']:<10} {(e['name'] or '—')[:12]:<12} "
                f"{e['last_date']:<12} {e['first_date']:<12} {sources}"
            )
    else:
        print("\n=== 新上榜 Top 5（按最近上榜时间倒序）===")
        print("区间内无新上榜股票。")

    # 推送飞书
    if args.push:
        content = _render_markdown(
            top10,
            recent_top,
            start_date=dates[-1],
            end_date=dates[0],
            trading_days_with_data=trading_days_with_data,
            total_unique=total_unique,
            avg_change=avg_change,
            median_change=median_change,
            max_change=max_change,
            min_change=min_change,
            pos_count=pos_count,
            neg_count=neg_count,
            changes_count=len(changes),
            total_count=len(top10),
        )
        title = f"📊 {args.date} 近1月上榜次数 Top 10 与新上榜 Top 5 回顾"
        ok = push_feishu("text", content=content, title=title)
        logger.info(f"{'✅' if ok else '❌'} 飞书回顾推送{'成功' if ok else '失败'}")
    else:
        logger.info("已跳过飞书推送（--push 0）")


if __name__ == "__main__":
    main()
