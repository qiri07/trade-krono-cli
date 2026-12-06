#!/usr/bin/env python3
"""全市场三周期 MACD 共振筛选 + 分析 + 飞书推送。

筛选逻辑（三线共振"向上或走平"）：
  - 日线 MACD DIF > 0 且 DIF 较前一交易日不下降（上升或走平）
  - 周线 MACD DIF > 0 且 DIF 较前一周不下降（上升或走平）
  - 月线 MACD DIF > 0 且 DIF 较前一月不下降（上升或走平）
  即三周期动能均处于零轴上方且未拐头向下，允许 DIF 走平，排除 DIF 已拐头向下的假共振。

用法：
  uv run python scripts/multi_line_resonance.py
  uv run python scripts/multi_line_resonance.py --date 2026-10-09
  uv run python scripts/multi_line_resonance.py --top 30
  uv run python scripts/multi_line_resonance.py --workers 10
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from loguru import logger

from scripts._utils import (
    PE_MAX_TECH,
    check_data_freshness,
    fetch_hk_pe_snapshot,
    fetch_pe_snapshot,
    get_astock_tickers,
    get_cache_db_path,
    is_etf_ticker,
    is_st_name,
    strip_ticker_prefix,
)
from scripts._utils.kline_share import get_kline_cached
from scripts.daily_analysis import ai_verify
from scripts.feishu_utils import load_config, send_notification
from scripts.universe_filter import consume_universe
from trade_krono_cli.kline_quality import repair_kline_df

# ── 路径常量 ─────────────────────────────────────────────────────────────────

_RESULTS_DIR = Path("outputs/results")
_RESULTS_DIR.mkdir(parents=True, exist_ok=True)

def _macd(values: pd.Series, fast: int = 12, slow: int = 26) -> tuple[float, float]:
    """计算给定价格序列的最新及前一期 MACD DIF 值。

    DIF = EMA(fast) - EMA(slow)。"向上"判定需比较 DIF 序列连续两期。

    下沉实现见 :func:`scripts.indicators.calc_macd_dif_series`；本函数为向后兼容包装。

    Parameters
    ----------
    values : pd.Series
        价格序列（收盘/重采样后收盘价），需带 DatetimeIndex 或至少 28 个数据点
    fast, slow : int
        MACD 参数，默认 (12, 26)

    Returns
    -------
    tuple[float, float]
        (最新 DIF, 前一期 DIF)。数据不足时返回 (nan, nan)。
    """
    from scripts.indicators import calc_macd_dif_series as _indicators_macd_series

    if len(values) < slow + 2:
        return float("nan"), float("nan")
    dif = _indicators_macd_series(values, fast=fast, slow=slow)
    try:
        return float(dif.iloc[-1]), float(dif.iloc[-2])
    except (IndexError, TypeError):
        return float("nan"), float("nan")


def _resample_close(df: pd.DataFrame, freq: str) -> pd.Series:
    """按指定频率重采样收盘价（使用每周/每月最后一个交易日的收盘价）。"""
    df = df.copy()
    df["timestamps"] = pd.to_datetime(df["timestamps"])
    df = df.set_index("timestamps").sort_index()
    close = df["close"].resample(freq).last().dropna()
    # 确保返回普通 Series（非 period 索引）
    return close.reset_index(drop=True)


def _compute_macd_for_ticker(ticker: str, db_path: Path) -> dict[str, Any] | None:
    """计算单只股票的日/周/月 MACD，返回共振结果或 None。

    Returns
    -------
    dict or None
        {ticker, d_macd, w_macd, m_macd, d_ok, w_ok, m_ok, ...}
        若三线均共振则 d_ok/w_ok/m_ok 均为 True
    """
    df = get_kline_cached(ticker, str(db_path))
    if df is None or df.empty:
        return None
    # 使用前清洗复权口径混入，避免假高低点扭曲均线/分位/波动率。
    repaired = repair_kline_df(df, ticker)
    if repaired is not None:
        df = repaired
    if df.empty or len(df) < 50:
        return None

    # timestamps 列统一为 datetime（兼容 str 与 datetime64 混存）
    df = df.copy()
    if not pd.api.types.is_datetime64_any_dtype(df["timestamps"]):
        df["timestamps"] = pd.to_datetime(df["timestamps"], errors="coerce")
    else:
        df["timestamps"] = pd.to_datetime(df["timestamps"])
    df = df.set_index("timestamps").sort_index()
    close = df["close"].astype(float)

    # 数据质量检查：收盘价应在合理范围内（排除极端异常值）
    close_clean = close[(close > 0) & (close < close.quantile(0.99) * 1.5)]
    if len(close_clean) < 50:
        return None
    # 除权日（单日涨跌幅 >30%）：前复权序列中除权跳变后价格体系切换，
    # 跳变后的行与跳变前行不可比，统一剔除跳变日及之后所有行，避免 MACD 污染
    daily_change_pct = close_clean.pct_change().abs()
    ex_dates = close_clean.index[daily_change_pct > 0.30]
    if not ex_dates.empty:
        close_clean = close_clean[close_clean.index < ex_dates.min()]
        if len(close_clean) < 50:
            return None

    # ── 日线 MACD（最新 DIF + 前一期 DIF）──
    d_macd, d_macd_prev = _macd(close_clean)
    if pd.isna(d_macd):
        return None

    # ── 周线 MACD ──
    w_macd, w_macd_prev = float("nan"), float("nan")
    try:
        w_series = close_clean.resample("W").last().dropna()
        w_macd, w_macd_prev = _macd(w_series)
    except Exception:
        pass

    # ── 月线 MACD ──
    m_macd, m_macd_prev = float("nan"), float("nan")
    try:
        m_series = close_clean.resample("ME").last().dropna()
        m_macd, m_macd_prev = _macd(m_series)
    except Exception:
        pass

    # 三线共振"向上或走平"：各周期 DIF > 0 且 DIF 较上期不下降（上升或走平）
    d_ok = not pd.isna(d_macd) and d_macd > 0 and d_macd >= d_macd_prev
    w_ok = not pd.isna(w_macd) and w_macd > 0 and w_macd >= w_macd_prev
    m_ok = not pd.isna(m_macd) and m_macd > 0 and m_macd >= m_macd_prev

    if not (d_ok and w_ok and m_ok):
        return None

    # ── 附加信息（使用清洗后的数据）──
    latest_close = float(close_clean.iloc[-1])
    prev_close = float(close_clean.iloc[-2]) if len(close_clean) > 1 else latest_close
    change_pct = (latest_close - prev_close) / prev_close * 100 if prev_close > 0 else 0.0

    ma5 = float(close_clean.iloc[-5:].mean()) if len(close_clean) >= 5 else latest_close
    ma10 = float(close_clean.iloc[-10:].mean()) if len(close_clean) >= 10 else latest_close
    ma20 = float(close_clean.iloc[-20:].mean()) if len(close_clean) >= 20 else latest_close

    # 均线信号
    if latest_close > ma5 > ma10 > ma20:
        ma_signal = "多头排列✅"
    elif latest_close < ma5 < ma10 < ma20:
        ma_signal = "空头排列❌"
    elif latest_close > ma5 and latest_close > ma10:
        ma_signal = "偏多"
    elif latest_close < ma5 and latest_close < ma10:
        ma_signal = "偏空"
    else:
        ma_signal = "震荡"

    # 综合评分（MACD DIF 相对上升强度 + 均线 + 涨跌幅）
    score = 0.0

    # MACD 评分：日/周/月 DIF 相对上升幅度（DIF 绝对值因股价量级不同不可比，统一用上升百分比）
    def _rise(dif_now: float, dif_prev: float) -> float:
        """DIF 相对上升幅度（%）：正值表示较上期上升。"""
        return (dif_now - dif_prev) / abs(dif_prev) * 100 if dif_prev != 0 else 100.0

    d_rise = _rise(d_macd, d_macd_prev)
    w_rise = _rise(w_macd, w_macd_prev) if not pd.isna(w_macd) else 0.0
    m_rise = _rise(m_macd, m_macd_prev) if not pd.isna(m_macd) else 0.0

    macd_score = min(max(d_rise * 5, 0), 100)  # DIF 日环比 +20% 即满分
    score += macd_score * 0.4
    if ma_signal == "多头排列✅":
        score += 25
    elif ma_signal == "偏多":
        score += 15
    # 涨跌幅评分
    change_score = min(max(change_pct * 5 + 50, 0), 100)
    score += change_score * 0.2
    # 周线/月线 DIF 上升强度
    w_score = min(max(w_rise * 5, 0), 100)
    m_score = min(max(m_rise * 5, 0), 100)
    score += (w_score + m_score) * 0.1

    return {
        "ticker": ticker,
        "d_macd": round(d_macd, 4),
        "w_macd": round(w_macd, 4) if not pd.isna(w_macd) else None,
        "m_macd": round(m_macd, 4) if not pd.isna(m_macd) else None,
        "close": round(latest_close, 2),
        "change_pct": round(change_pct, 2),
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "ma_signal": ma_signal,
        "score": round(score, 1),
        "trend": "强势上涨" if change_pct > 3 else ("震荡偏多" if change_pct > 0 else "弱势"),
    }


def _build_summary_card(results: list[dict[str, Any]], date: str, ai_result: dict[str, str]) -> str:
    """构建飞书推送摘要卡片。"""
    total = len(results)
    lines = [f"📊 **三周期 MACD 共振筛选 {date}**", f"共振股票：**{total} 只**", ""]

    # 按评分排序
    sorted_results = sorted(results, key=lambda x: x["score"], reverse=True)

    # Top 10
    if sorted_results:
        lines.append("### 🏆 TOP 10 推荐")
        lines.append("| 排名 | 代码 | 名称 | 收盘 | 涨跌% | 日MACD | 周MACD | 月MACD | PE | 评分 |")
        lines.append(
            "|:----:|------|------|-----:|------:|-------:|-------:|-------:|-----:|-----:|"
        )
        for i, r in enumerate(sorted_results[:10], 1):
            name = r.get("name", "?")
            pe = r.get("pe", None)
            pe_str = f"{pe:.1f}" if pe is not None else "-"
            lines.append(
                f"| {i} | {r['ticker']} | {name} "
                f"| {r['close']} | {r['change_pct']:+.2f}% "
                f"| {r['d_macd']:+.4f} | {r['w_macd'] if r.get('w_macd') is not None else '-'} "
                f"| {r['m_macd'] if r.get('m_macd') is not None else '-'} "
                f"| {pe_str} | {r['score']} |"
            )
        lines.append("")

    # 全量列表
    if len(sorted_results) > 10:
        lines.append("### 📋 全部共振股票")
        for r in sorted_results[10:]:
            name = r.get("name", "?")
            lines.append(
                f"- {r['ticker']} {name}: 收盘={r['close']}, "
                f"日MACD={r['d_macd']:+.4f}, 周MACD={r['w_macd'] if r.get('w_macd') is not None else 'N/A'}, "
                f"月MACD={r['m_macd'] if r.get('m_macd') is not None else 'N/A'}, "
                f"评分={r['score']}"
            )
        lines.append("")

    # AI 核实
    if ai_result and ai_result.get("analysis_summary", "").strip():
        lines.append("### 🤖 AI 核实")
        lines.append(ai_result["analysis_summary"])
        lines.append("")

    lines.append("---")
    lines.append(
        "筛选条件：日/周/月 MACD DIF>0 且 DIF 较上期不下降（三线共振向上/走平），PE>0，非ST，评分≥50"
    )
    lines.append(f"数据日期：{date}")
    return "\n".join(lines)


def _run_scan(
    tickers: list[str],
    db_path: Path,
    workers: int = 20,
    progress_interval: int = 200,
) -> list[dict[str, Any]]:
    """并发扫描所有股票，筛选三线共振标的。"""
    results: list[dict[str, Any]] = []
    total = len(tickers)
    start_time = time.time()

    def _worker(ticker: str) -> dict[str, Any] | None:
        try:
            return _compute_macd_for_ticker(ticker, db_path)
        except Exception as e:
            logger.debug(f"  {ticker} 处理异常: {str(e)[:80]}")
            return None

    logger.info(f"步骤 1/3：扫描 {total} 只股票...")
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_worker, t): t for t in tickers}
        completed = 0
        for future in as_completed(futures):
            r = future.result()
            if r is not None:
                if is_etf_ticker(r.get("ticker", "")):
                    r["is_etf"] = True
                results.append(r)
            completed += 1
            if completed % progress_interval == 0 or completed == total:
                elapsed = time.time() - start_time
                rate = completed / elapsed if elapsed > 0 else 0
                eta = (total - completed) / rate / 60 if rate > 0 else 0
                logger.info(
                    f"  进度: {completed}/{total} ({completed * 100 // total}%), 已找到 {len(results)} 只共振, 预计剩余 {eta:.1f} 分钟"
                )

    logger.info(
        f"步骤 1/3：扫描完成（{time.time() - start_time:.1f}s），共振股票 {len(results)} 只"
    )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="全市场三周期 MACD 共振筛选")
    parser.add_argument("--date", default=None, help="分析日期（默认今天）")
    parser.add_argument("--top", type=int, default=0, help="只返回前N只（0=全部）")
    parser.add_argument("--workers", type=int, default=20, help="并发数（默认20）")
    parser.add_argument("--push", type=int, default=1, help="飞书推送：1=是 0=否，默认 1")
    args = parser.parse_args()

    _load_env = None
    try:
        from scripts.daily_analysis import _load_env as _le

        _load_env = _le
    except Exception:
        pass
    if _load_env:
        _load_env()

    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    logger.info(f"📊 三周期 MACD 共振筛选，日期={date_str}，并发={args.workers}")

    # 数据检查
    logger.info(f"[数据检查] {check_data_freshness(logger.info)}")

    # 获取股票列表
    db_path = get_cache_db_path()
    tickers = get_astock_tickers(db_path, logger.info)
    if not tickers:
        logger.error("❌ 未找到任何股票，退出")
        sys.exit(1)

    # ── 前置统一股票池过滤（ST/北交所/ETF/次新/停牌/低价/低流动性/市值） ──
    tickers = consume_universe(tickers, date_str, label="三线共振")
    if not tickers:
        logger.warning("⚠️  前置股票池过滤后无剩余标的，退出")
        sys.exit(0)

    # 扫描
    results = _run_scan(tickers, db_path, workers=args.workers)

    # 获取 PE 快照（用于名称填充和筛选；ETF 无 PE，纯技术面豁免）
    pe_map: dict[str, dict[str, Any]] = {}
    a_stocks = [
        r["ticker"]
        for r in results
        if not r["ticker"].startswith("hk.") and not is_etf_ticker(r["ticker"])
    ]
    hk_stocks = [r["ticker"] for r in results if r["ticker"].startswith("hk.")]
    try:
        pe_map = fetch_pe_snapshot(a_stocks)
    except Exception as e:
        logger.debug(f"PE 获取失败: {str(e)[:80]}")
    if hk_stocks:
        try:
            hk_pe_map = fetch_hk_pe_snapshot(hk_stocks)
            pe_map.update(hk_pe_map)
            logger.info(f"📊 港股 PE 获取：{len(hk_pe_map)}/{len(hk_stocks)} 只")
        except Exception as e:
            logger.debug(f"港股 PE 获取失败: {str(e)[:80]}")
    etf_in_results = [r for r in results if r.get("is_etf")]
    if etf_in_results:
        logger.info(f"📊 ETF 纯技术面参与: {len(etf_in_results)} 只（豁免 PE 门槛）")
    for r in results:
        code = strip_ticker_prefix(r["ticker"])
        entry = pe_map.get(code)
        if entry:
            r["name"] = entry.get("name", "")
            r["pe"] = entry.get("pe")

    # ── 过滤：ST 股、PE∈(0,30)（ETF 豁免）、评分<50 ──
    removed_st = 0
    removed_pe = 0
    removed_score = 0
    filtered: list[dict[str, Any]] = []
    for r in results:
        if r.get("is_etf"):
            # ETF 无基本面指标，技术面达标即保留
            if r["score"] >= 50:
                filtered.append(r)
            else:
                removed_score += 1
            continue
        name = r.get("name", "")
        if is_st_name(name):
            removed_st += 1
            continue
        pe = r.get("pe")
        if pe is None or pe <= 0 or pe >= PE_MAX_TECH:
            removed_pe += 1
            logger.debug(
                "  剔除 {} PE={}（{}）",
                r.get("ticker"),
                pe if pe is not None else "缺失",
                "亏损/无效" if pe is not None and pe <= 0 else ("PE过高" if pe is not None else "缺失"),
            )
            continue
        if r["score"] < 50:
            removed_score += 1
            continue
        filtered.append(r)

    etf_passed = sum(1 for r in filtered if r.get("is_etf"))
    logger.info(
        f"📊 过滤完成：共振 {len(results)} 只 → "
        f"剔除 ST {removed_st} 只、PE∉(0,{PE_MAX_TECH:g})/缺失 {removed_pe} 只、评分<50 {removed_score} 只 → "
        f"有效 {len(filtered)} 只（含ETF {etf_passed} 只纯技术面）"
    )
    results = filtered

    # 按评分排序
    results.sort(key=lambda x: x["score"], reverse=True)
    if args.top > 0:
        results = results[: args.top]

    # 保存原始结果
    result_file = _RESULTS_DIR / f"macd_resonance_{date_str}.json"
    result_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"💾 结果已保存: {result_file}")

    # AI 核实
    ai_result: dict[str, str] = {}
    if results:
        logger.info("🤖 启动 AI 核实...")
        try:
            ai_result = ai_verify(results[:30], date_str)
            ai_file = _RESULTS_DIR / f"macd_resonance_{date_str}_ai.json"
            ai_file.write_text(
                json.dumps(ai_result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            summary_text = ai_result.get("analysis_summary", "")
            if not summary_text or summary_text.startswith("LLM"):
                ai_result = {}
                logger.info("AI 核实跳过：LLM 未配置")
            else:
                logger.info(f"AI 核实完成：{summary_text[:80]}")
        except Exception as e:
            logger.warning(f"AI 核实失败: {str(e)[:100]}")
            ai_result = {}

    # 飞书推送（仅汇总推送，不逐只推送）
    if results and args.push:
        summary = _build_summary_card(results, date_str, ai_result)
        config = load_config()

        ok = send_notification(
            mode="text",
            config=config,
            content=summary,
            title=f"📊 三周期 MACD 共振筛选 {date_str}",
        )
        logger.info(f"{'✅' if ok else '❌'} 汇总飞书推送完成")
    else:
        logger.warning("⚠️ 未找到三线共振股票")


if __name__ == "__main__":
    main()
