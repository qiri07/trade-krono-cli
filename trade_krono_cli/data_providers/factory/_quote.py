"""trade_krono_cli.data_providers.factory._quote — 实时行情拉取逻辑。

职责：
  · 按优先级降级的实时行情拉取（fetch_quote）
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import DataProvider, RealtimeQuote
    from trade_krono_cli.data_providers.factory import DataProviderFactory


def fetch_quote(factory: DataProviderFactory, ticker: str) -> RealtimeQuote | None:
    """获取实时行情，按优先级尝试各 Provider。

    Returns
    -------
    RealtimeQuote | None
    """
    from ._chain import chain_for_ticker

    chain = chain_for_ticker(factory, ticker)
    for name in chain:
        provider = factory.get_provider(name)
        if provider is None:
            continue
        if not provider.supports_quote:
            continue
        if not factory._provider_healthy(name, provider):
            continue
        # 获取限流许可
        wait_time = factory._rate_limiter.acquire(name)
        if wait_time > 0:
            logger.debug(f"⏳ {name} 限流等待 {wait_time:.1f}s: {ticker} 行情")
            time.sleep(wait_time)

        # 带指数退避重试；重试耗尽后降级到下一个 provider
        def fetch_one(
            _provider: DataProvider = provider, _ticker: str = ticker
        ) -> RealtimeQuote | None:
            return _provider.fetch_quote(_ticker)

        quote = factory._retry_fetch(name, ticker, fetch_one, op_label="行情")
        if quote is not None:
            return quote
        # 空数据不立即放弃，继续降级到下一个 Provider（备用源自动切换）
        logger.debug(f"{name} 返回空行情: {ticker}，继续降级")
    return None
