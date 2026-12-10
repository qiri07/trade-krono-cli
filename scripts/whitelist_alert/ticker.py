from __future__ import annotations

from scripts._utils.ticker import normalize_ticker_key
from scripts.daily_analysis.names import _get_stock_name


def _normalize_ticker(code: str) -> str:
    """把白名单中的裸代码/带前缀代码统一为 sh./sz. 格式，供 K 线查找使用。"""
    return normalize_ticker_key(code)


def _to_thscode(code: str) -> str:
    """把 6 位裸代码转为同花顺 thscode 格式（SH.600000 / SZ.000001）。"""
    norm = normalize_ticker_key(code)
    if norm.startswith("sh."):
        return f"SH.{norm[3:]}"
    if norm.startswith("sz."):
        return f"SZ.{norm[3:]}"
    return norm


def _get_name(ticker: str) -> str:
    """获取股票名称，优先本地缓存，缺失返回空字符串。"""
    return _get_stock_name(ticker)
