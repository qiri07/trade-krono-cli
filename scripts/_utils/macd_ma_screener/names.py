"""scripts._utils.macd_ma_screener.names — 股票名称映射批量解析。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from scripts._utils import get_astock_tickers, get_cache_db_path, get_sqlite_conn
from scripts._utils.ticker import strip_ticker_prefix
from scripts.daily_analysis.names import _get_stock_name as _da_get_stock_name
from scripts.stock_name_cache import resolve_stock_names

if TYPE_CHECKING:
    from sqlite3 import Connection


def _fetch_all_stock_names(date_str: str) -> dict[str, str]:
    """批量解析全市场股票名称，优先本地 SQLite 缓存，缺失补漏。

    从 kline_cache 读取所有 A 股/ETF ticker（已排除北交所/港股），
    先一次性从 ``stock_name_cache`` 批量读取已缓存名称（命中不联网），
    对缺失的 ticker 逐只 baostock 查询并写回缓存，实现「每日仅补漏」。

    返回 {6位裸代码: 名称} 映射，与原 baostock 全表拉取接口兼容。
    """
    all_tickers = get_astock_tickers(get_cache_db_path())
    if not all_tickers:
        logger.warning("⚠️ kline_cache 无 ticker，名称映射为空")
        return {}

    conn: Connection | None = None
    try:
        conn = get_sqlite_conn(get_cache_db_path())
        try:
            prefixed_map = resolve_stock_names(
                conn, all_tickers, query_name=_da_get_stock_name
            )
        finally:
            if conn is not None:
                conn.close()
    except Exception as e:
        logger.warning(f"⚠️ 名称缓存批量读取失败，降级为空映射: {str(e)[:80]}")
        if conn is not None:
            conn.close()
        return {}

    # 转为 {6位裸代码: 名称}，保持与原接口兼容
    names: dict[str, str] = {}
    for ticker, name in prefixed_map.items():
        bare = strip_ticker_prefix(ticker)
        names[bare] = name
    logger.info(
        f"✅ 名称映射解析完成：{len(names)} 只（缓存命中 + 本次补漏）"
    )
    return names
