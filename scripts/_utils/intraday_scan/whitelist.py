"""scripts/_utils/intraday_scan/whitelist.py — 盘中扫描白名单构造与 ticker 归一化。"""

from __future__ import annotations

from loguru import logger

from scripts._utils import filter_stock_universe, is_bse_or_hk, normalize_ticker_key
from scripts.daily_analysis import _get_dynamic_whitelist, _get_whitelist


def _load_whitelist() -> list[str]:
    """合并静态白名单 + 动态巴菲特白名单，返回带前缀的 A 股 ticker（排除北交所/港股）。"""
    static = _get_whitelist()
    static_codes = [c.strip() for c in static.split(",") if c.strip()]
    dynamic = _get_dynamic_whitelist()
    seen: set[str] = set()
    merged: list[str] = []
    for code in static_codes + dynamic:
        code = code.strip()
        if not code or is_bse_or_hk(code):
            continue
        normed = normalize_ticker_key(code)
        if normed in seen:
            continue
        seen.add(normed)
        merged.append(normed)
    return merged


def _normalize_tickers(raw: list[str]) -> list[str]:
    """将裸代码或带前缀代码统一归一化为 sh./sz. 前缀格式，排除北交所/港股。

    前缀过滤统一走 :func:`scripts._utils.filter_stock_universe`（默认剔除
    北交所/港股，保留 A 股与 ETF），避免与其它脚本口径分叉。
    """
    seen: set[str] = set()
    uniq: list[str] = []
    for t in raw:
        t = t.strip()
        if not t:
            continue
        normed = normalize_ticker_key(t)
        if normed in seen:
            continue
        seen.add(normed)
        uniq.append(normed)

    kept = filter_stock_universe(uniq)
    kept_set = set(kept)
    skipped = [t for t in uniq if t not in kept_set]
    if skipped:
        logger.debug(f"跳过北交所/港股 {len(skipped)} 只: {skipped}")
    return kept
