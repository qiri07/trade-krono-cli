"""trade_krono_cli.data_providers.factory._benchmark_adapter — 自适应优先级 Benchmark 适配。

职责：
  · Provider 排名缓存 TTL（rank_cache_ttl_sec）
  · 单个 Provider 延迟 benchmark（benchmark_provider）
  · 排名缓存读写（get_cached_ranked_chain / write_ranked_chain）
  · 全 provider 延迟 benchmark（bench_all）
  · 获取并缓存按速度排序的 Provider 链（get_ranked_chain_for_ticker）
  · 清除排名缓存（invalidate_rank_cache）
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from trade_krono_cli.config import get_settings
from trade_krono_cli.data_providers.factory_benchmark import (
    _bench_factory_provider,
    bench_all_providers,
    get_cached_ranked_chain_factory,
    get_ranked_chain_for_ticker_factory,
    invalidate_rank_cache_factory,
    write_ranked_chain_factory,
)

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.benchmark import _BenchResult
    from trade_krono_cli.data_providers.factory import DataProviderFactory


def rank_cache_ttl_sec() -> int:
    """Provider 排名缓存 TTL（秒），从 Settings 读取。"""
    return get_settings().provider_rank_cache_ttl_sec


def benchmark_provider(factory: DataProviderFactory, name: str, ticker: str) -> _BenchResult:
    """Benchmark 单个 Provider（委托 factory_benchmark）。"""
    return _bench_factory_provider(factory, name, ticker)


def get_cached_ranked_chain(
    factory: DataProviderFactory, ticker_type: str
) -> tuple[list[str], float] | None:
    """读取排名缓存（委托 factory_benchmark）。"""
    return get_cached_ranked_chain_factory(
        factory._rank_cache, factory._rank_lock, rank_cache_ttl_sec(), ticker_type
    )


def write_ranked_chain(factory: DataProviderFactory, ticker_type: str, ranked_chain: list[str]) -> None:
    """写入排名缓存（委托 factory_benchmark）。"""
    write_ranked_chain_factory(
        factory._rank_cache, factory._rank_lock, ticker_type, ranked_chain
    )


def bench_all(
    factory: DataProviderFactory,
    ticker: str = "sh.600519",
    workers: int | None = None,
) -> list[_BenchResult]:
    """对所有可用 Provider 进行延迟 benchmark，按速度排序。

    Parameters
    ----------
    factory : DataProviderFactory
        工厂实例。
    ticker : str
        用于测试的代表性 ticker（默认沪深主板大盘股）
    workers : int | None
        并发 benchmark 线程数，默认 _bench_workers()

    Returns
    -------
    list[_BenchResult]
        按 latency_ms 升序排列（越快越靠前），失败的排在末尾
    """
    return bench_all_providers(factory, ticker=ticker, workers=workers)


def get_ranked_chain_for_ticker(factory: DataProviderFactory, ticker: str) -> list[str]:
    """获取并缓存按速度排序的 Provider 链（ticker 类型级缓存，TTL 10 分钟）。

    同一 ticker 类型（sh/sz/bj）共享缓存。
    北交所（bj.）股票 tonghuashun 始终置顶，不受 benchmark 结果影响。
    """
    return get_ranked_chain_for_ticker_factory(factory, ticker)


def invalidate_rank_cache(factory: DataProviderFactory, ticker_type: str) -> None:
    """清除指定 ticker 类型的 Provider 排名缓存。

    Parameters
    ----------
    factory : DataProviderFactory
        工厂实例。
    ticker_type : str
        ticker 前缀，如 "sh"、"sz"、"bj"
    """
    invalidate_rank_cache_factory(factory, ticker_type)
    logger.info(f"🗑️ 已清除 {ticker_type} Provider 排名缓存")
