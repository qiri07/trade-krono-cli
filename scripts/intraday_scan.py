#!/usr/bin/env python3
"""盘中技术信号扫描器 — 分钟 K 线上检测金叉 / 多头 / MACD / 三线共振。

数据源：
  - 分钟 K 线：akshare ``stock_zh_a_minute``（支持 5/15/30/60min，覆盖股票 + ETF，约 13 个月）
  - 实时价：腾讯财经 ``fetch_realtime_quote``（免费无 key）

mootdx 通达信行情服务器在本网络环境不可达，故盘中 K 线改用 akshare 新浪分钟接口。

核心逻辑已拆分至 scripts/_utils/intraday_scan/ 包；本文件仅保留
argparse CLI 与 main() 入口，以及需与测试 monkeypatch 目标保持一致的
模块级名称绑定（_fetch_minute_bars / _check_resonance / _get_price /
_scan_one / scan），保持 `uv run python scripts/intraday_scan.py` 的调用
方式不变。

用法：
  # 扫白名单（静态 + 巴菲特动态白名单合并），全部 4 类信号
  uv run python scripts/intraday_scan.py

  # 仅检测 MA5×MA13 金叉
  uv run python scripts/intraday_scan.py --mode golden_cross

  # 三线共振（5min + 15min + 60min 三周期 MACD DIF 同时 > 0）
  uv run python scripts/intraday_scan.py --mode resonance

  # 指定股票代码（裸代码或带前缀均可）
  uv run python scripts/intraday_scan.py --tickers "600519,000858,510300"

  # 至少命中 2 类信号才显示
  uv run python scripts/intraday_scan.py --min-signals 2

  # 飞书推送
  uv run python scripts/intraday_scan.py --push 1
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import pandas as pd
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console

from scripts._utils import (
    CACHE_DB,
    get_astock_tickers,
    get_cache_db_path,
    get_sqlite_conn,
    is_etf_ticker,
)
from scripts._utils.intraday_scan import (
    _MODE_TO_SIGNALS,
    _REF_IDX,  # noqa: F401  测试通过 scripts.intraday_scan._REF_IDX 引用，保留模块级绑定
    PRIMARY_PERIOD,
    RESONANCE_PERIODS,
    SIG_GOLDEN_CROSS,
    SIG_MACD_RISING,
    SIG_MULTI_HEAD,
    SIG_RESONANCE,
    IntradayResult,
    _build_feishu_card,
    _build_rich_table,
    _calc_ma,
    _calc_macd_dif,
    _check_golden_cross,
    _check_macd_rising,
    _check_multi_head,
    _load_whitelist,
    _normalize_tickers,
    _save_json,
    _ticker_to_akshare_symbol,
    get_ref_idx,
    is_trading_day,
)
from scripts.daily_analysis.names import _get_stock_name as _da_get_stock_name
from scripts.feishu_utils import load_config, send_notification
from scripts.stock_name_cache import resolve_stock_names
from scripts.universe_filter import consume_universe

# 项目根目录（供结果目录使用）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _fetch_minute_bars(ticker: str, period: str = PRIMARY_PERIOD) -> pd.DataFrame | None:
    """拉取指定周期分钟 K 线，返回按时间升序的 DataFrame（close 已转 float）。

    失败或无数据时返回 None。
    """
    import akshare as ak

    symbol = _ticker_to_akshare_symbol(ticker)
    try:
        df = ak.stock_zh_a_minute(symbol=symbol, period=period, adjust="")
    except Exception as e:
        logger.debug(f"akshare 分钟 K 线异常 {ticker} {period}m: {str(e)[:150]}")
        return None
    if df is None or df.empty:
        return None
    df = df.copy()
    for col in ("open", "high", "low", "close", "volume", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["close"])
    if df.empty:
        return None
    df = df.sort_values("day").reset_index(drop=True)
    return df


def _check_resonance(ticker: str, ref_idx: int = -2) -> bool:
    """三线共振盘中变体：5min / 15min / 60min 三周期 MACD DIF 同时 > 0 且上升。

    仅判断 DIF > 0 会把“三线共振向下（DIF>0 但下降）”也误报为共振；
    加上 DIF[i] > DIF[i-1] 的方向条件，与 macd_rising 口径一致。
    """
    i = ref_idx
    for period in RESONANCE_PERIODS:
        df = _fetch_minute_bars(ticker, period)
        if df is None or len(df) < 30:
            return False
        closes = df["close"].tolist()
        dif = _calc_macd_dif(closes)
        if len(dif) <= abs(i):
            return False
        di = dif[i]
        if di != di or di <= 0:  # NaN 或非正，排除
            return False
        if di <= dif[i - 1]:  # DIF 未上升（向下/持平），排除
            return False
    return True


def _get_price(ticker: str, fallback_close: float | None) -> float | None:
    """腾讯财经实时价（降级：分钟 K 线最新 close）。"""
    try:
        from trade_krono_cli.data import fetch_realtime_quote

        q = fetch_realtime_quote(ticker)
        if q.get("price") is not None:
            return float(q["price"])
    except Exception:
        pass
    return fallback_close


def _resolve_name(ticker: str, name_map: dict[str, str]) -> str:
    """从已解析的名称映射中读取股票名称，未收录返回空字符串。

    名称映射由 :func:`scan` 在进入并发前统一批量解析（优先本地 SQLite
    缓存，缺失补漏），此处仅做只读查表，并发安全。
    """
    return name_map.get(ticker, "")


def _scan_one(ticker: str, signals: list[str], name_map: dict[str, str]) -> IntradayResult:
    """扫描单只股票，返回命中结果。

    主周期（15min）拉一次；三线共振模式会额外拉 5min/60min。

    盘中时段使用倒数第2根（最后一根未完成），收盘后使用倒数第1根（已完成）。
    """
    result = IntradayResult(
        ticker=ticker,
        name=_resolve_name(ticker, name_map) or _da_get_stock_name(ticker),
        is_etf=is_etf_ticker(ticker),
    )

    # 动态确定参考 K 线索引：盘中用 -2，收盘后用 -1
    ref_idx = get_ref_idx()

    if SIG_RESONANCE in signals:
        if _check_resonance(ticker, ref_idx=ref_idx):
            result.signals.append(SIG_RESONANCE)

    # 主周期信号
    df = _fetch_minute_bars(ticker, PRIMARY_PERIOD)
    closes = df["close"].tolist() if df is not None else []
    fallback_close = closes[ref_idx] if len(closes) > abs(ref_idx) else None

    for sig in signals:
        if sig == SIG_RESONANCE:
            continue  # 上面已处理
        if not closes:
            continue
        if sig == SIG_GOLDEN_CROSS and _check_golden_cross(closes, ref_idx=ref_idx):
            result.signals.append(sig)
            result.detail["ma5"] = _calc_ma(closes, 5)[ref_idx]
            result.detail["ma13"] = _calc_ma(closes, 13)[ref_idx]
        elif sig == SIG_MULTI_HEAD and _check_multi_head(closes, ref_idx=ref_idx):
            result.signals.append(sig)
            result.detail["ma5"] = _calc_ma(closes, 5)[ref_idx]
            result.detail["ma10"] = _calc_ma(closes, 10)[ref_idx]
            result.detail["ma20"] = _calc_ma(closes, 20)[ref_idx]
            result.detail["price"] = closes[ref_idx]
        elif sig == SIG_MACD_RISING and _check_macd_rising(closes, ref_idx=ref_idx):
            result.signals.append(sig)
            result.detail["dif"] = _calc_macd_dif(closes)[ref_idx]

    if result.signals:
        result.price = _get_price(ticker, fallback_close)
        if "price" not in result.detail and result.price is not None:
            result.detail["price"] = result.price

    return result


def scan(
    tickers: list[str],
    signals: list[str] | None = None,
    max_workers: int = 2,
    min_signals: int = 1,
    verbose: bool = True,
) -> list[IntradayResult]:
    """并行扫描股票列表，返回命中至少 min_signals 个信号的结果（按信号数降序）。"""
    target_signals = signals if signals is not None else _MODE_TO_SIGNALS["all"]
    if verbose:
        logger.info(
            f"🔍 盘中扫描：{len(tickers)} 只 | 信号: {target_signals} | 并发: {max_workers}"
        )

    # ── 批量预解析股票名称（优先本地 SQLite 缓存，命中不联网；缺失在并发中
    #     由 _scan_one 逐只兜底查询并写回缓存）───────────────────────────
    name_map: dict[str, str] = {}
    try:
        _conn = get_sqlite_conn(CACHE_DB)
        try:
            name_map = resolve_stock_names(_conn, tickers)
        finally:
            _conn.close()
        if verbose:
            logger.info(
                f"📛 股票名称缓存命中 {len(name_map)}/{len(tickers)} 只，"
                f"其余在扫描中逐只补漏"
            )
    except Exception as e:
        logger.debug(f"批量读取股票名称缓存失败，将逐只兜底查询: {e}")

    t0 = time.time()
    hits: list[IntradayResult] = []

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(_scan_one, t, target_signals, name_map): t for t in tickers
        }
        for future in as_completed(futures):
            ticker = futures[future]
            try:
                res = future.result()
                if len(res.signals) >= min_signals:
                    hits.append(res)
            except Exception as e:
                logger.warning(f"扫描异常 {ticker}: {e}")

    elapsed = time.time() - t0
    hits.sort(key=lambda r: len(r.signals), reverse=True)

    if verbose:
        logger.info(f"✅ 完成：{len(hits)} 只命中 / {len(tickers)} 只扫描（{elapsed:.1f}s）")

    return hits


def main() -> None:
    parser = argparse.ArgumentParser(description="盘中技术信号扫描器")
    parser.add_argument(
        "--tickers",
        type=str,
        default=None,
        help="逗号分隔代码（裸代码或带前缀），未指定则扫白名单",
    )
    parser.add_argument(
        "--mode",
        type=str,
        default="all",
        choices=list(_MODE_TO_SIGNALS.keys()),
        help="信号模式（默认 all）",
    )
    parser.add_argument(
        "--min-signals",
        type=int,
        default=1,
        help="至少命中 N 个信号才显示（默认 1）",
    )
    parser.add_argument("--push", type=int, default=1, help="飞书推送：1=汇总推送")
    parser.add_argument("--verbose", type=int, default=1, help="0=安静模式")
    parser.add_argument(
        "--all",
        action="store_true",
        default=False,
        help="扫描全市场 A 股（缓存数据库内所有 A 股，排除北交所/港股，保留 ETF），默认只扫白名单",
    )
    args = parser.parse_args()

    if not is_trading_day():
        logger.info("📅 今日为非交易日（周末），跳过盘中技术信号扫描")
        return

    console = Console()
    if args.tickers:
        tickers = _normalize_tickers(args.tickers.split(","))
    elif args.all:
        db_path = get_cache_db_path()
        tickers = get_astock_tickers(db_path, logger.info)
        logger.info(f"全市场 A 股：{len(tickers)} 只（已排除北交所/港股）")
    else:
        tickers = _load_whitelist()

    # ── 前置统一股票池过滤（ST/北交所/ETF/次新/停牌/低价/低流动性/市值） ──
    tickers = consume_universe(tickers, label="盘中扫描")
    if not tickers:
        console.print("[yellow]⚠️ 前置股票池过滤后无剩余标的，退出[/yellow]")
        return

    logger.info(f"扫描范围：{len(tickers)} 只 | 模式：{args.mode} | min-signals={args.min_signals}")

    results = scan(
        tickers=tickers,
        signals=_MODE_TO_SIGNALS[args.mode],
        min_signals=args.min_signals,
        verbose=bool(args.verbose),
    )

    if results:
        console.print(_build_rich_table(results))
    else:
        console.print("[dim]无命中信号（当前时段无符合全部条件的股票）[/dim]")

    out_path = _save_json(results, mode=args.mode)
    logger.info(f"💾 结果已保存: {out_path}")

    if args.push and results:
        config = load_config()
        card = _build_feishu_card(results, mode=args.mode)
        ok = send_notification(
            mode="text",
            config=config,
            content=card,
            title=f"⚡️ 盘中扫描 {datetime.now().strftime('%H:%M')} — 命中 {len(results)} 只",
        )
        logger.info(f"{'✅' if ok else '❌'} 飞书推送完成")
    elif args.push and not results:
        logger.debug("无命中，跳过飞书推送")


if __name__ == "__main__":
    main()
