"""trade_krono_cli.data_providers.factory._metadata — 元数据拉取逻辑。

职责：
  · 按优先级尝试各 Provider 并合并元数据（fetch_metadata）
  · 分别获取 K 线 / 行情 / 元数据并合并（fetch_merged）
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any  # Any: merged 字典值类型不固定，取决于 Provider 返回字段

from loguru import logger

from trade_krono_cli.data_providers.base import StockMetadata

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import DataProvider
    from trade_krono_cli.data_providers.factory import DataProviderFactory


def fetch_metadata(factory: DataProviderFactory, ticker: str) -> StockMetadata | None:
    """获取股票元数据，按优先级尝试各 Provider 并合并结果。

    策略：遍历所有 provider，收集各自非空字段，最终合并为一条完整元数据。
    同花顺提供 PE/PB/行业，baostock 提供 IPO 日期，互补无冲突。

    Returns
    -------
    StockMetadata | None
    """
    from ._chain import chain_for_ticker

    chain = chain_for_ticker(factory, ticker)
    merged: dict[str, Any] = {"ticker": ticker}
    found_any = False
    for name in chain:
        provider = factory.get_provider(name)
        if provider is None:
            continue
        if not provider.supports_metadata:
            continue
        if not factory._provider_healthy(name, provider):
            continue
        # 获取限流许可
        wait_time = factory._rate_limiter.acquire(name)
        if wait_time > 0:
            logger.debug(f"⏳ {name} 限流等待 {wait_time:.1f}s: {ticker} 元数据")
            time.sleep(wait_time)

        # 带指数退避重试；重试耗尽后降级到下一个 provider
        def fetch_one(
            _provider: DataProvider = provider, _ticker: str = ticker
        ) -> StockMetadata | None:
            return _provider.fetch_metadata(_ticker)

        meta = factory._retry_fetch(name, ticker, fetch_one, op_label="元数据")
        if meta is None:
            continue
        found_any = True
        logger.debug(f"✅ 元数据获取成功: {ticker} ← {name}")
        # 合并非空字段（后面的 provider 覆盖前面的同名字段）
        if meta.pe_ttm is not None:
            merged["pe_ttm"] = meta.pe_ttm
        if meta.pb is not None:
            merged["pb"] = meta.pb
        if meta.industry is not None:
            merged["industry"] = meta.industry
        if meta.ipo_date is not None and merged.get("ipo_date") is None:
            merged["ipo_date"] = meta.ipo_date
        if meta.out_date is not None and merged.get("out_date") is None:
            merged["out_date"] = meta.out_date
        if meta.is_st and not merged.get("is_st"):
            merged["is_st"] = meta.is_st
        if meta.source is not None and (meta.pe_ttm is not None or meta.pb is not None):
            merged["source"] = meta.source
    if not found_any:
        return None
    return StockMetadata(**merged)


def fetch_merged(
    factory: DataProviderFactory,
    ticker: str,
    start_date: str,
    end_date: str,
    frequency: str = "d",
    adjustflag: str = "1",
) -> dict:
    """从不同 Provider 分别获取 K 线 / 行情 / 元数据，合并返回。

    每个维度独立降级，确保最大可用性。

    Returns
    -------
    dict with keys: kline, quote, metadata
    """
    from ._kline import fetch_kline
    from ._quote import fetch_quote

    kline = fetch_kline(factory, ticker, start_date, end_date, frequency, adjustflag)
    quote = fetch_quote(factory, ticker)
    metadata = fetch_metadata(factory, ticker)

    return {
        "kline": kline,
        "quote": quote,
        "metadata": metadata,
    }
