"""财务指标持久化缓存 — get_financial / set_financial。

财务指标（PE(TTM)、PB、ROE、资产负债率、分红等）按季度更新，
TTL 缺省 90 天，避免 universe_filter 在流程内对每只候选股
串行调用 3 次 akshare（stock_value_em / stock_financial_analysis_indicator /
stock_history_dividend_detail）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trade_krono_cli.cache.base import Cache

from trade_krono_cli.cache.json_table import JsonCacheTable

# 季度 TTL：90 天（秒），财报季度更新，日频无意义
_QUARTER_TTL = 90 * 86400

# 行业字段与财务缓存共享同一 TTL（90 天），行业分类（证监会行业代码）变动频率极低
INDUSTRY_TTL = _QUARTER_TTL


class FinancialCache(JsonCacheTable):
    """财务指标缓存操作集。"""

    _table = "financial_cache"
    _key_cols: tuple[str, ...] = ("ticker", "date")
    _log_name = "财务缓存"

    def __init__(self, cache: Cache) -> None:
        super().__init__(cache)

    def get_financial(self, ticker: str, date_str: str) -> dict | None:
        """从缓存获取指定股票在给定日期的财务指标；过期/缺失返回 None。"""
        return self.get(  # type: ignore[no-any-return]
            ticker=ticker,
            date=date_str,
        )

    def set_financial(
        self,
        ticker: str,
        date_str: str,
        data: dict,
        ttl: float = _QUARTER_TTL,
    ) -> None:
        """写入财务指标缓存（upsert，已存在则覆盖并刷新 created/ttl）。"""
        self.set(data, ttl, ticker=ticker, date=date_str)
