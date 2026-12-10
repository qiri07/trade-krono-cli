"""trade_krono_cli.data_providers.tencent_provider.quote — 代码归一化与批量行情。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from loguru import logger

import trade_krono_cli.data_providers.tencent_provider as tp  # noqa: PLC0415

from .constants import _QUOTE_BATCH_INTERVAL_SEC, _QUOTE_BATCH_SIZE
from .parsers import _iter_quote_blocks, _quote_from_values

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import RealtimeQuote


def _to_tencent_symbol(ticker: str) -> str:
    """归一化 ticker 为腾讯代码格式（``sh600519`` / ``sz000858`` / ``bj920080``）。

    Args:
        ticker: 归一化 ticker（如 ``sh.600519``、``sz.000858``、``bj.920080``）。

    Returns:
        Tencent 代码字符串。

    Raises:
        ValueError: 无法解析为 6 位数字代码时。
    """
    code = ticker.strip()
    prefix = "sh"
    bare = code
    if "." in code:
        p, bare = code.split(".", 1)
        if p.lower() in ("sh", "sz", "bj"):
            prefix = p.lower()
    bare = bare.strip()
    if not bare.isdigit() or len(bare) != 6:
        raise ValueError(f"tencent: 无法解析的股票代码 {ticker}")
    if bare.startswith(("15", "16", "18")) or bare.startswith(("0", "3")):
        # 深市代码段（0 始深证主板 / 3 始创业板 / 15/16/18 深证 ETF）→ sz
        prefix = "sz"
    return f"{prefix}{bare}"


def fetch_quotes_batch(
    tickers: list[str],
) -> dict[str, RealtimeQuote]:
    """批量获取实时行情（单次 HTTP 最多 60 只，避免逐票请求）。

    腾讯 ``qt.gtimg.cn/q=`` 支持逗号分隔的多代码查询，本函数把 ticker
    按 60 只分批请求，一次解析整批行情，供市值/名称/PE 等全市场前置
    过滤使用。

    Args:
        tickers: 股票代码列表（``sh.600519`` / ``sz.000858``，北交所自动跳过）。

    Returns:
        成功获取的 ticker → :class:`RealtimeQuote` 映射；单批失败时跳过该批。
    """
    # RealtimeQuote 从 base 导入（运行时导入避免循环依赖）
    from trade_krono_cli.data_providers.base import RealtimeQuote  # noqa: PLC0415, F401

    symbol_to_ticker: dict[str, str] = {}
    for ticker in tickers:
        try:
            symbol_to_ticker[_to_tencent_symbol(ticker)] = ticker
        except ValueError:
            continue

    results: dict[str, RealtimeQuote] = {}
    symbols = list(symbol_to_ticker)
    for start in range(0, len(symbols), _QUOTE_BATCH_SIZE):
        chunk = symbols[start : start + _QUOTE_BATCH_SIZE]
        url = f"https://qt.gtimg.cn/q={','.join(chunk)}"
        try:
            data = tp._tencent_http_get(url, None)
        except RuntimeError as exc:
            logger.warning(f"tencent 批量行情请求失败（第 {start // _QUOTE_BATCH_SIZE + 1} 批）: {exc}")
            continue
        for key, vals in _iter_quote_blocks(data):
            tk = symbol_to_ticker.get(key)
            if tk is None:
                continue
            quote = _quote_from_values(vals, tk)
            if quote is not None:
                results[tk] = quote
        time.sleep(_QUOTE_BATCH_INTERVAL_SEC)
    return results


__all__ = [
    "_to_tencent_symbol",
    "fetch_quotes_batch",
]
