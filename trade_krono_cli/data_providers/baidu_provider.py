"""data_providers.baidu_provider — 百度股市通数据源实现。

通过 akshare ``stock_zh_valuation_baidu`` 接口访问百度股市通
（gushitong.baidu.com）的 A 股估值数据，提供历史 PE/PB/市值序列。

数据维度：
  - K 线：不支持（百度股市通 opendata API 不提供 OHLCV）
  - 实时行情：不支持
  - 元数据：支持（PE TTM / PB / 总市值，基于历史估值序列取最新值）

优势：
  - 免费、无需 API Key
  - 提供历史日频估值数据（近一年/三年/五年/十年/全部），适合回测与历史分析
  - 作为现有数据源的估值维度补充，在主源缺失 PE/PB 时自动降级使用
"""

from __future__ import annotations

import time
from typing import Any

from loguru import logger

from trade_krono_cli.data_providers.base import (
    DataProvider,
    KlineData,
    RealtimeQuote,
    StockMetadata,
)
from trade_krono_cli.utils import safe_float

# 百度股市通估值指标 → StockMetadata 字段映射
_INDICATOR_TO_FIELD: dict[str, str] = {
    "市盈率(TTM)": "pe_ttm",
    "市净率": "pb",
    "总市值": "market_cap",
}

# 需要拉取的指标列表（用于 fetch_metadata 一次性获取多个维度）
_NEEDED_INDICATORS: list[str] = ["市盈率(TTM)", "市净率", "总市值"]

# 进程级缓存：ticker → (timestamp, {field: value})
_metadata_cache: dict[str, tuple[float, dict[str, float | None]]] = {}
_METADATA_CACHE_TTL_SEC = 300  # 5 分钟


class BaiduFinanceProvider(DataProvider):
    """百度股市通数据源实现（历史估值数据）。"""

    name = "baidu"
    supports_kline = False
    supports_quote = False
    supports_metadata = True

    # ── 懒加载 ────────────────────────────────────────────────

    _ak: Any = None

    @classmethod
    def _ensure_import(cls) -> None:
        if cls._ak is not None:
            return
        try:
            import akshare as ak  # type: ignore

            cls._ak = ak
        except ImportError:
            msg = "akshare 未安装，无法使用百度股市通数据源。请运行: uv add akshare"
            raise RuntimeError(msg)

    # ── 内部转换工具 ──────────────────────────────────────────

    @staticmethod
    def _ticker_to_code(ticker: str) -> str:
        """将 sh.600519 格式转换为百度股市通的 600519 格式。"""
        return ticker.rsplit(".", maxsplit=1)[-1]

    # ── 核心接口实现 ──────────────────────────────────────────

    def fetch_kline(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
    ) -> KlineData | None:
        """百度股市通不提供 K 线数据。"""
        return None

    def fetch_quote(self, ticker: str) -> RealtimeQuote | None:
        """百度股市通不提供实时行情快照。"""
        return None

    def fetch_metadata(self, ticker: str) -> StockMetadata | None:
        """从百度股市通历史估值序列中提取最新 PE/PB/市值。

        调用 akshare ``stock_zh_valuation_baidu`` 获取近一年估值序列，
        取最新一条记录作为当前元数据。进程级缓存 5 分钟，避免重复拉取。

        Args:
            ticker: 股票代码（如 ``sh.600519``）。

        Returns:
            StockMetadata 或 None（拉取失败时）。
        """
        self._ensure_import()
        code = self._ticker_to_code(ticker)

        # 检查缓存
        now = time.time()
        cached = _metadata_cache.get(ticker)
        if cached is not None and (now - cached[0]) < _METADATA_CACHE_TTL_SEC:
            cached_fields = cached[1]
            if any(v is not None for v in cached_fields.values()):
                return StockMetadata(
                    ticker=ticker,
                    pe_ttm=cached_fields.get("pe_ttm"),
                    pb=cached_fields.get("pb"),
                    source=self.name,
                )

        # 拉取各指标的最新值
        fields: dict[str, float | None] = {
            "pe_ttm": None,
            "pb": None,
            "market_cap": None,
        }
        for indicator in _NEEDED_INDICATORS:
            field_name = _INDICATOR_TO_FIELD.get(indicator)
            if field_name is None:
                continue
            try:
                df = self._ak.stock_zh_valuation_baidu(
                    symbol=code,
                    indicator=indicator,
                    period="近一年",
                )
                if df is not None and not df.empty:
                    # 取最新一条记录的 value
                    latest_value = safe_float(df.iloc[-1]["value"])
                    if latest_value is not None and latest_value > 0:
                        fields[field_name] = latest_value
            except Exception as e:
                logger.debug(f"{self.name} 拉取 {indicator} 失败 {ticker}: {str(e)[:100]}")

        # 写入缓存
        _metadata_cache[ticker] = (now, fields)

        # 至少有一个字段非空才返回
        if all(v is None for v in fields.values()):
            return None

        return StockMetadata(
            ticker=ticker,
            pe_ttm=fields.get("pe_ttm"),
            pb=fields.get("pb"),
            source=self.name,
        )

    def fetch_valuation_history(
        self,
        ticker: str,
        indicator: str = "市盈率(TTM)",
        period: str = "近一年",
    ) -> list[tuple[str, float]] | None:
        """拉取百度股市通历史估值序列。

        Parameters
        ----------
        ticker : str
            股票代码（如 ``sh.600519``）。
        indicator : str
            指标名称，可选 "总市值" / "市盈率(TTM)" / "市盈率(静)" / "市净率" / "市现率"。
        period : str
            时间范围，可选 "近一年" / "近三年" / "近五年" / "近十年" / "全部"。

        Returns
        -------
        list[tuple[str, float]] | None
            [(date_str, value), ...] 或 None（失败时）。
        """
        self._ensure_import()
        code = self._ticker_to_code(ticker)
        try:
            df = self._ak.stock_zh_valuation_baidu(
                symbol=code,
                indicator=indicator,
                period=period,
            )
            if df is None or df.empty:
                return None
            history: list[tuple[str, float]] = []
            for _, row in df.iterrows():
                val = safe_float(row["value"])
                if val is not None:
                    history.append((str(row["date"]), val))
            return history
        except Exception as e:
            logger.debug(f"{self.name} 历史估值拉取失败 {ticker}: {str(e)[:100]}")
            return None

    def health_check(self) -> bool:
        """检查百度股市通数据源可用性。"""
        try:
            self._ensure_import()
            df = self._ak.stock_zh_valuation_baidu(
                symbol="600519",
                indicator="市盈率(TTM)",
                period="近一年",
            )
            return df is not None and not df.empty
        except Exception as e:
            logger.debug(f"{self.name} health check 异常: {e}")
            return False

    # ── 批量获取 ──────────────────────────────────────────────

    def fetch_metadata_batch(
        self,
        tickers: list[str],
        max_workers: int = 8,
    ) -> dict[str, StockMetadata]:
        """批量获取股票元数据。

        逐票调用 fetch_metadata，进程级缓存避免重复拉取。
        """
        results: dict[str, StockMetadata] = {}
        if not tickers:
            return results
        for ticker in tickers:
            meta = self.fetch_metadata(ticker)
            if meta is not None:
                results[ticker] = meta
        return results
