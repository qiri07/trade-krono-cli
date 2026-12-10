"""trade_krono_cli.data_providers.factory._batch — 批量拉取逻辑。

职责：
  · 批量实时行情拉取（fetch_quotes_batch）
  · 批量元数据拉取（fetch_metadata_batch）
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import RealtimeQuote, StockMetadata
    from trade_krono_cli.data_providers.factory import DataProviderFactory


def fetch_quotes_batch(
    factory: DataProviderFactory,
    tickers: list[str],
    max_workers: int = 8,
) -> dict[str, RealtimeQuote]:
    """批量获取实时行情，按 Provider 链顺序尝试，合并结果。

    对每个 Provider 依次调用其批量方法，后续 Provider 只补充前面
    未获取到的 ticker。akshare 会复用全市场快照缓存，其他 Provider
    使用并发单票拉取。

    Parameters
    ----------
    factory : DataProviderFactory
        工厂实例。
    tickers : list[str]
        股票代码列表。
    max_workers : int
        并发线程数，传给各 Provider 的批量方法。

    Returns
    -------
    dict[str, RealtimeQuote]
        成功获取的 ticker → 行情映射。
    """
    from ._chain import provider_chain

    results: dict[str, RealtimeQuote] = {}
    remaining = list(tickers)
    for name in provider_chain(factory):
        if not remaining:
            break
        provider = factory.get_provider(name)
        if provider is None or not provider.supports_quote:
            continue
        if not factory._provider_healthy(name, provider):
            continue
        wait_time = factory._rate_limiter.acquire(name)
        if wait_time > 0:
            logger.debug(f"⏳ {name} 限流等待 {wait_time:.1f}s: 批量行情")
            time.sleep(wait_time)
        try:
            batch = provider.fetch_quotes_batch(remaining, max_workers=max_workers)
            if batch:
                results.update(batch)
                found = set(batch.keys())
                remaining = [t for t in remaining if t not in found]
                factory._rate_limiter.record_success(name)
                factory._record_provider_success(name)
                logger.debug(
                    f"✅ 批量行情 {name}: 获取 {len(batch)} 只，剩余 {len(remaining)} 只"
                )
        except Exception as e:  # noqa: BLE001
            factory._record_provider_fail(name)
            logger.warning(f"{name} 批量行情异常: {str(e)[:100]}")
    return results


def fetch_metadata_batch(
    factory: DataProviderFactory,
    tickers: list[str],
    max_workers: int = 8,
) -> dict[str, StockMetadata]:
    """批量获取股票元数据，按 Provider 链顺序尝试，合并结果。

    对每个 Provider 依次调用其批量方法，后续 Provider 只补充前面
    未获取到的 ticker。

    Parameters
    ----------
    factory : DataProviderFactory
        工厂实例。
    tickers : list[str]
        股票代码列表。
    max_workers : int
        并发线程数，传给各 Provider 的批量方法。

    Returns
    -------
    dict[str, StockMetadata]
        成功获取的 ticker → 元数据映射。
    """
    from ._chain import provider_chain

    results: dict[str, StockMetadata] = {}
    remaining = list(tickers)
    for name in provider_chain(factory):
        if not remaining:
            break
        provider = factory.get_provider(name)
        if provider is None or not provider.supports_metadata:
            continue
        if not factory._provider_healthy(name, provider):
            continue
        wait_time = factory._rate_limiter.acquire(name)
        if wait_time > 0:
            logger.debug(f"⏳ {name} 限流等待 {wait_time:.1f}s: 批量元数据")
            time.sleep(wait_time)
        try:
            batch = provider.fetch_metadata_batch(remaining, max_workers=max_workers)
            if batch:
                results.update(batch)
                found = set(batch.keys())
                remaining = [t for t in remaining if t not in found]
                factory._rate_limiter.record_success(name)
                factory._record_provider_success(name)
                logger.debug(
                    f"✅ 批量元数据 {name}: 获取 {len(batch)} 只，剩余 {len(remaining)} 只"
                )
        except Exception as e:  # noqa: BLE001
            factory._record_provider_fail(name)
            logger.warning(f"{name} 批量元数据异常: {str(e)[:100]}")
    return results
