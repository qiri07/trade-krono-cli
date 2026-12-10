"""trade_krono_cli.data_providers.factory._kline — K 线拉取逻辑。

职责：
  · 单个 Provider 带指数退避重试的 K 线拉取（fetch_kline_with_retry）
  · 按优先级降级的 K 线拉取（fetch_kline）
  · 指定 Provider K 线拉取，不做降级（fetch_kline_from_provider）
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from loguru import logger

from trade_krono_cli.config import get_settings
from trade_krono_cli.data_providers.factory_retry import (
    FetchRetryPolicy,
)
from trade_krono_cli.data_providers.factory_retry import (
    fetch_kline_with_retry as _fetch_kline_with_retry_policy,
)

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import DataProvider, KlineData
    from trade_krono_cli.data_providers.factory import DataProviderFactory


def _fetch_kline_with_retry(
    factory: DataProviderFactory,
    provider: DataProvider,
    name: str,
    ticker: str,
    start_date: str,
    end_date: str,
    frequency: str,
    adjustflag: str,
    max_retries: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    timeout_sec: float | None = None,
    retry_on: tuple[type[Exception], ...] = (ConnectionError, TimeoutError, OSError),
) -> KlineData | None:
    """对单个 Provider 带指数退避重试地拉取 K 线。

    重试耗尽后返回 None，由调用方决定是否降级到下一个 Provider。
    429 限流错误会触发 provider 冷却期，避免持续打击已限流的源。

    只有在 ``retry_on`` 指定的异常类型，或异常消息包含 ``429``/``rate limit``
    时才会重试；其他异常（如硬故障的 ``RuntimeError``）立即放弃并降级。
    这避免对明确不可恢复的错误做无谓重试，保持降级链路的响应速度。

    若 ``max_retries``/``base_delay``/``max_delay`` 为 None，则从全局 Settings
    中读取（对应环境变量 ``RATE_LIMIT_MAX_RETRIES`` /
    ``RATE_LIMIT_BASE_BACKOFF`` / ``RATE_LIMIT_MAX_BACKOFF``）。
    若 ``timeout_sec`` 为 None，则从 Settings ``provider_timeout_sec`` 读取。

    Returns
    -------
    KlineData | None
        成功返回数据，重试耗尽或空数据返回 None。
    """
    # 允许显式覆盖重试参数；否则使用实例级策略
    policy = factory._retry_policy
    if max_retries is not None or base_delay is not None or max_delay is not None:
        policy = FetchRetryPolicy(
            max_retries=max_retries if max_retries is not None else policy.max_retries,
            base_delay=base_delay if base_delay is not None else policy.base_delay,
            max_delay=max_delay if max_delay is not None else policy.max_delay,
        )

    return _fetch_kline_with_retry_policy(
        provider=provider,
        name=name,
        ticker=ticker,
        start_date=start_date,
        end_date=end_date,
        frequency=frequency,
        adjustflag=adjustflag,
        policy=policy,
        rate_limiter=factory._rate_limiter,
        record_fail=factory._record_provider_fail,
        record_success=factory._record_provider_success,
        record_429=factory._rate_limiter.record_429,
        timeout_sec=timeout_sec,
    )


def fetch_kline(
    factory: DataProviderFactory,
    ticker: str,
    start_date: str,
    end_date: str,
    frequency: str = "d",
    adjustflag: str = "1",
    timeout_sec: float | None = None,
) -> KlineData | None:
    """拉取 K 线数据，带限流和重试，按优先级尝试各 Provider，失败自动降级。

    北交所（bj.）股票由 baostock/mootdx 不支持，强制优先使用 tonghuashun。

    若 ``timeout_sec`` 为 None，则从 Settings ``provider_timeout_sec`` 读取。

    Returns
    -------
    KlineData | None
    """
    if timeout_sec is None:
        timeout_sec = get_settings().provider_timeout_sec

    from ._chain import chain_for_ticker

    chain = chain_for_ticker(factory, ticker)

    for name in chain:
        provider = factory.get_provider(name)
        if provider is None:
            continue
        if not provider.supports_kline:
            logger.debug(f"{name}: 不支持 K 线，跳过")
            continue
        if not factory._provider_healthy(name, provider):
            # 健康检查可能因瞬时网络抖动失败（如 RemoteDisconnected），不直接跳过，
            # 而是继续尝试实际拉取；实际拉取本身有重试与失败处理，失败后再降级。
            logger.debug(f"{name}: 健康检查未通过，仍尝试实际拉取")

        # 获取限流许可，如果需要等待则先等待
        wait_time = factory._rate_limiter.acquire(name)
        if wait_time > 0:
            logger.debug(f"⏳ {name} 限流等待 {wait_time:.1f}s: {ticker}")
            time.sleep(wait_time)

        # 带指数退避重试；重试耗尽后降级到下一个 provider
        data = _fetch_kline_with_retry(
            factory,
            provider,
            name,
            ticker,
            start_date,
            end_date,
            frequency,
            adjustflag,
            timeout_sec=timeout_sec,
        )
        if data is not None:
            return data
    logger.warning(f"❌ 所有 Provider 均无法获取 K 线: {ticker}")
    return None


def fetch_kline_from_provider(
    factory: DataProviderFactory,
    provider_name: str,
    ticker: str,
    start_date: str,
    end_date: str,
    frequency: str = "d",
    adjustflag: str = "1",
    timeout_sec: float | None = None,
) -> KlineData | None:
    """从指定 Provider 拉取 K 线（带限流 + 指数退避重试），不做降级。

    用于「该市场只有唯一有效数据源」的场景（如港股 ``akshare_hk``），
    避免默认降级链对其他市场源发起无效请求。

    若 ``timeout_sec`` 为 None，则从 Settings ``provider_timeout_sec`` 读取。

    Args:
        provider_name: Provider 名称，如 ``"akshare_hk"``。
        ticker: 标准化 ticker，如 ``"hk.00700"``。
        start_date: 起始日期 ``YYYY-MM-DD``。
        end_date: 结束日期 ``YYYY-MM-DD``。
        frequency: K 线周期，默认日线。
        adjustflag: 复权方式，默认 ``"1"``（后复权）。
        timeout_sec: 单次调用超时上限（秒）。缺省从 Settings ``provider_timeout_sec`` 读取。

    Returns:
        :class:`KlineData`；Provider 不可用或无数据时返回 ``None``。
    """
    if timeout_sec is None:
        timeout_sec = get_settings().provider_timeout_sec

    provider = factory.get_provider(provider_name)
    if provider is None or not provider.supports_kline:
        logger.warning(f"{provider_name}: Provider 不可用或不支持 K 线")
        return None

    wait_time = factory._rate_limiter.acquire(provider_name)
    if wait_time > 0:
        time.sleep(wait_time)

    return factory._fetch_kline_with_retry(
        provider,
        provider_name,
        ticker,
        start_date,
        end_date,
        frequency,
        adjustflag,
        timeout_sec=timeout_sec,
    )
