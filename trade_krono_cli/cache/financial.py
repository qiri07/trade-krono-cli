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


class FinancialCoreCache(JsonCacheTable):
    """财报段跨日复用缓存（按 ticker 单键 + report_period 日期戳校验）。

    财报段字段（ROE/扣非/现金流/负债率/分红/行业）与分析日期无关，
    只在报告期变更时失效。键为 ticker 单列，条目内携带 report_period
    戳：命中时校验戳与当前报告期一致才复用，避免报告期切换后沿用旧数据。
    """

    _table = "financial_core"
    _key_cols: tuple[str, ...] = ("ticker",)
    _log_name = "财报段缓存"

    def __init__(self, cache: Cache) -> None:
        super().__init__(cache)

    def get_core(self, ticker: str) -> dict | None:
        """获取财报段缓存（未过期）；过期/缺失返回 None。"""
        return self.get(ticker=ticker)  # type: ignore[no-any-return]

    def set_core(self, ticker: str, data: dict, ttl: float = _QUARTER_TTL) -> None:
        """写入财报段缓存（upsert，已存在则覆盖并刷新 created/ttl）。"""
        self.set(data, ttl, ticker=ticker)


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
