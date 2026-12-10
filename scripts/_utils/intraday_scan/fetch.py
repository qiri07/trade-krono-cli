"""scripts/_utils/intraday_scan/fetch.py — akshare 股票代码符号转换。"""

from __future__ import annotations


def _ticker_to_akshare_symbol(ticker: str) -> str:
    """sh.600519 → sh600519（akshare stock_zh_a_minute 期望的符号格式）。"""
    prefix, _, code = ticker.partition(".")
    prefix = prefix.lower()
    if prefix not in ("sh", "sz"):
        # 归一化后非 sh/sz 的代码（如 bj）无法用新浪分钟接口
        prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
    return f"{prefix}{code}"
