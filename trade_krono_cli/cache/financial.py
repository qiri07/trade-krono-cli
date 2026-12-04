"""财务指标持久化缓存 — get_financial / set_financial。

财务指标（PE(TTM)、PB、ROE、资产负债率、分红等）按季度更新，
TTL 缺省 90 天，避免 universe_filter 在流程内对每只候选股
串行调用 3 次 akshare（stock_value_em / stock_financial_analysis_indicator /
stock_history_dividend_detail）。
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from trade_krono_cli.cache.base import Cache


# 季度 TTL：90 天（秒），财报季度更新，日频无意义
_QUARTER_TTL = 90 * 86400

# 行业字段与财务缓存共享同一 TTL（90 天），行业分类（证监会行业代码）变动频率极低
INDUSTRY_TTL = _QUARTER_TTL


class FinancialCache:
    """财务指标缓存操作集。"""

    def __init__(self, cache: Cache) -> None:
        self._cache = cache

    def get_financial(self, ticker: str, date_str: str) -> dict | None:
        """从缓存获取指定股票在给定日期的财务指标；过期/缺失返回 None。"""
        row = self._cache._query_one(
            "SELECT data, created, ttl FROM financial_cache WHERE ticker=? AND date=?",
            (ticker, date_str),
        )
        if row is None:
            return None
        data, created, ttl = row
        if ttl < 0 or (ttl > 0 and time.time() - created > ttl):
            return None
        try:
            return json.loads(data)
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning(
                f"⚠️ 财务缓存数据损坏，按未命中处理 ticker={ticker} date={date_str}: {exc}"
            )
            return None

    def set_financial(
        self,
        ticker: str,
        date_str: str,
        data: dict,
        ttl: float = _QUARTER_TTL,
    ) -> None:
        """写入财务指标缓存（upsert，已存在则覆盖并刷新 created/ttl）。"""
        payload = json.dumps(data, ensure_ascii=False).encode()

        def _upsert(conn) -> None:
            existing = conn.execute(
                "SELECT 1 FROM financial_cache WHERE ticker=? AND date=?",
                (ticker, date_str),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE financial_cache SET data=?, ttl=?, created=? "
                    "WHERE ticker=? AND date=?",
                    (payload, ttl, time.time(), ticker, date_str),
                )
                logger.debug(f"📦 财务缓存更新: {ticker} date={date_str}")
            else:
                conn.execute(
                    "INSERT INTO financial_cache "
                    "(ticker, date, ttl, data, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (ticker, date_str, ttl, payload, time.time()),
                )
                logger.debug(f"📦 财务缓存写入: {ticker} date={date_str}")

        self._cache._transaction(_upsert)
