"""data_providers.factory.core — DataProviderFactory 核心实现。

DataProviderFactory：Provider 实例生命周期管理、带降级的 K 线/行情/元数据/
批量拉取、自适应优先级 benchmark。核心逻辑已拆分至同包子模块（函数式风格，
与 factory_benchmark / factory_circuit / factory_retry 一致）：

- _chain                  — default_fallbacks / provider_chain / chain_for_ticker
- _kline                  — _fetch_kline_with_retry / fetch_kline / fetch_kline_from_provider
- _quote                  — fetch_quote
- _metadata               — fetch_metadata / fetch_merged
- _batch                  — fetch_quotes_batch / fetch_metadata_batch
- _benchmark_adapter      — rank_cache_ttl_sec / benchmark_provider / ranked chain 缓存

DataProviderFactory 方法委托给上述子模块函数，保持对外接口完全兼容。

模块级单例 get_data_factory / reset_data_factory 保留在包的 __init__.py 中，以便
测试能 patch `trade_krono_cli.data_providers.factory.get_settings`
与 `factory.get_data_factory`。
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any  # Any: fetch_fn 返回类型随 Provider 决定，无法精确类型化

from trade_krono_cli.data_providers.base import StockMetadata
from trade_krono_cli.data_providers.factory_circuit import (
    ProviderCircuitBreaker,
)
from trade_krono_cli.data_providers.factory_providers import (
    ProviderInstanceManager,
)
from trade_krono_cli.data_providers.factory_retry import FetchRetryPolicy
from trade_krono_cli.data_providers.rate_limiter import RateLimiter

from ._batch import fetch_metadata_batch as _batch_fetch_metadata_batch
from ._batch import fetch_quotes_batch as _batch_fetch_quotes_batch
from ._benchmark_adapter import bench_all as _bench_all
from ._benchmark_adapter import get_cached_ranked_chain as _get_cached_ranked_chain
from ._benchmark_adapter import (
    get_ranked_chain_for_ticker as _get_ranked_chain_for_ticker,
)
from ._benchmark_adapter import invalidate_rank_cache as _invalidate_rank_cache
from ._benchmark_adapter import rank_cache_ttl_sec as _rank_cache_ttl_sec
from ._chain import chain_for_ticker as _chain_for_ticker
from ._chain import default_fallbacks as _default_fallbacks
from ._chain import provider_chain as _provider_chain
from ._chain import provider_chain_for_ticker as _provider_chain_for_ticker
from ._kline import _fetch_kline_with_retry as _kline_fetch_kline_with_retry
from ._kline import fetch_kline as _kline_fetch_kline
from ._kline import fetch_kline_from_provider as _kline_fetch_kline_from_provider
from ._metadata import fetch_merged as _metadata_fetch_merged
from ._metadata import fetch_metadata as _metadata_fetch_metadata
from ._quote import fetch_quote as _quote_fetch_quote

if TYPE_CHECKING:
    from collections.abc import Callable

    from trade_krono_cli.data_providers.base import DataProvider, KlineData, RealtimeQuote

# 向后兼容：_BenchResult 供测试直接 import（运行时可用）
from trade_krono_cli.data_providers.benchmark import _BenchResult  # noqa: TC001


class DataProviderFactory(ProviderInstanceManager):
    """数据源工厂，管理 Provider 实例生命周期并实现自动降级。

    设计要点：
      - 进程级单例缓存，避免重复创建 Provider
      - lazy import：只在首次使用时导入依赖包
      - 健康检查优先：尝试前检查 Provider 可用性（委托 ProviderCircuitBreaker）
      - 维度拆分：K 线 / 行情 / 元数据可来自不同源
    """

    # 自适应优先级缓存：ticker_type → (ranked_chain, timestamp)
    _rank_cache: dict[str, tuple[list[str], float]] = {}
    _rank_lock = threading.Lock()

    # 全局限流器
    _rate_limiter = RateLimiter.get_instance()

    # 向后兼容：保留模块级熔断器引用（实际逻辑委托给 ProviderCircuitBreaker 实例）
    _circuit: ProviderCircuitBreaker | None = None
    _circuit_lock = threading.Lock()

    def __init__(
        self, primary: str = "baostock", fallbacks: list[str] | None = None
    ) -> None:
        """初始化工厂。

        Parameters
        ----------
        primary : str
            主数据源名称，默认 "baostock"
        fallbacks : list[str] | None
            备用数据源列表，按优先级排列
        """
        self.primary = primary
        self.fallbacks = fallbacks or _default_fallbacks()
        # 实例级熔断器
        self._circuit = ProviderCircuitBreaker()
        # 重试策略（可覆盖）
        self._retry_policy = FetchRetryPolicy()

    @staticmethod
    def _default_fallbacks() -> list[str]:
        """默认降级顺序（委托给 _chain.default_fallbacks），保留作为类方法以供测试复用。"""
        return _default_fallbacks()

    # ── 核心接口：带降级的拉取方法（委托子模块）─────────────────────────

    @property
    def provider_chain(self) -> list[str]:
        """返回按优先级排列的完整 Provider 链."""
        return _provider_chain(self)

    def _chain_for_ticker(self, ticker: str) -> list[str]:
        """根据 ticker 前缀返回本实例的最优 Provider 链."""
        return _chain_for_ticker(self, ticker)

    def chain_for_ticker(self, ticker: str) -> list[str]:
        """根据 ticker 前缀返回本实例的最优 Provider 链（公开接口）。

        与 :meth:`_chain_for_ticker` 等价，供运行时入口与外部调用方使用。
        """
        return self._chain_for_ticker(ticker)

    @staticmethod
    def _provider_chain_for_ticker(ticker: str) -> list[str]:
        """向后兼容的静态入口（使用全局工厂单例）。"""
        return _provider_chain_for_ticker(ticker)

    def _fetch_kline_with_retry(
        self,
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
        """对单个 Provider 带指数退避重试地拉取 K 线."""
        return _kline_fetch_kline_with_retry(
            self,
            provider,
            name,
            ticker,
            start_date,
            end_date,
            frequency,
            adjustflag,
            max_retries=max_retries,
            base_delay=base_delay,
            max_delay=max_delay,
            timeout_sec=timeout_sec,
            retry_on=retry_on,
        )

    def fetch_kline(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
        timeout_sec: float | None = None,
    ) -> KlineData | None:
        """拉取 K 线数据，带限流和重试，按优先级尝试各 Provider，失败自动降级."""
        return _kline_fetch_kline(self, ticker, start_date, end_date, frequency, adjustflag, timeout_sec=timeout_sec)

    def fetch_kline_from_provider(
        self,
        provider_name: str,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
        timeout_sec: float | None = None,
    ) -> KlineData | None:
        """从指定 Provider 拉取 K 线（带限流 + 指数退避重试），不做降级."""
        return _kline_fetch_kline_from_provider(
            self, provider_name, ticker, start_date, end_date, frequency, adjustflag, timeout_sec=timeout_sec
        )

    def fetch_quote(self, ticker: str) -> RealtimeQuote | None:
        """获取实时行情，按优先级尝试各 Provider."""
        return _quote_fetch_quote(self, ticker)

    def fetch_metadata(self, ticker: str) -> StockMetadata | None:
        """获取股票元数据，按优先级尝试各 Provider 并合并结果."""
        return _metadata_fetch_metadata(self, ticker)

    def fetch_merged(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
    ) -> dict:
        """从不同 Provider 分别获取 K 线 / 行情 / 元数据，合并返回."""
        return _metadata_fetch_merged(self, ticker, start_date, end_date, frequency, adjustflag)

    def fetch_quotes_batch(
        self,
        tickers: list[str],
        max_workers: int = 8,
    ) -> dict[str, RealtimeQuote]:
        """批量获取实时行情，按 Provider 链顺序尝试，合并结果."""
        return _batch_fetch_quotes_batch(self, tickers, max_workers=max_workers)

    def fetch_metadata_batch(
        self,
        tickers: list[str],
        max_workers: int = 8,
    ) -> dict[str, StockMetadata]:
        """批量获取股票元数据，按 Provider 链顺序尝试，合并结果."""
        return _batch_fetch_metadata_batch(self, tickers, max_workers=max_workers)

    # ── 共享基础设施 ──────────────────────────────────────────────────

    def _retry_fetch(
        self,
        name: str,
        ticker: str,
        fetch_fn: Callable[[], Any],
        op_label: str = "",
        max_retries: int | None = None,
        base_delay: float | None = None,
        max_delay: float | None = None,
    ) -> Any | None:
        """对单个 Provider 调用带指数退避重试的通用封装."""
        policy = self._retry_policy
        if max_retries is not None or base_delay is not None or max_delay is not None:
            policy = FetchRetryPolicy(
                max_retries=max_retries if max_retries is not None else policy.max_retries,
                base_delay=base_delay if base_delay is not None else policy.base_delay,
                max_delay=max_delay if max_delay is not None else policy.max_delay,
            )

        return FetchRetryPolicy.execute(
            policy,
            name=name,
            ticker=ticker,
            fetch_fn=fetch_fn,
            op_label=op_label,
            rate_limiter=self._rate_limiter,
            record_fail=self._record_provider_fail,
            record_success=self._record_provider_success,
            record_429=self._rate_limiter.record_429,
        )

    # ── Provider 实例管理（继承自 ProviderInstanceManager）──────────────

    # get_provider / get_providers / available_providers / health_check_all
    # reset_cache / _get_provider_class 均继承自 ProviderInstanceManager

    # ── ProviderCircuitBreaker 封装 ─────────────────────────────────────

    def _provider_healthy(self, name: str, provider: DataProvider) -> bool:
        """带短 TTL 缓存和连续失败熔断的 Provider 健康检查（委托 circuit breaker）。"""
        circuit = self._get_circuit()
        return circuit.is_provider_healthy(name, provider)

    def _record_provider_fail(self, name: str) -> None:
        """记录一次 Provider 调用失败，用于熔断计数。"""
        self._get_circuit().record_provider_fail(name)

    def _record_provider_success(self, name: str) -> None:
        """记录一次 Provider 调用成功，重置熔断计数。"""
        self._get_circuit().record_provider_success(name)

    def _get_circuit(self) -> ProviderCircuitBreaker:
        """获取（或创建）本实例的熔断器。"""
        if self._circuit is None:
            self._circuit = ProviderCircuitBreaker()
        return self._circuit

    # ── Benchmark / 排名缓存（委托 _benchmark_adapter）──────────────────

    def rank_cache_ttl_sec(self) -> int:
        """Provider 排名缓存 TTL（秒），从 Settings 读取。"""
        return _rank_cache_ttl_sec()

    def _benchmark_provider(self, name: str, ticker: str) -> _BenchResult:
        """Benchmark 单个 Provider（委托 factory_benchmark）。"""
        from trade_krono_cli.data_providers import factory_benchmark

        return factory_benchmark._bench_factory_provider(self, name, ticker)

    def _get_cached_ranked_chain(self, ticker_type: str) -> tuple[list[str], float] | None:
        """读取排名缓存（委托 factory_benchmark）。"""
        return _get_cached_ranked_chain(self, ticker_type)

    def _write_ranked_chain(self, ticker_type: str, ranked_chain: list[str]) -> None:
        """写入排名缓存（委托 factory_benchmark）。"""
        from ._benchmark_adapter import write_ranked_chain as _write_ranked_chain

        _write_ranked_chain(self, ticker_type, ranked_chain)

    def bench_all(
        self,
        ticker: str = "sh.600519",
        workers: int | None = None,
    ) -> list[_BenchResult]:
        """对所有可用 Provider 进行延迟 benchmark，按速度排序."""
        return _bench_all(self, ticker=ticker, workers=workers)

    def get_ranked_chain_for_ticker(self, ticker: str) -> list[str]:
        """获取并缓存按速度排序的 Provider 链（ticker 类型级缓存，TTL 10 分钟）."""
        return _get_ranked_chain_for_ticker(self, ticker)

    def invalidate_rank_cache(self, ticker_type: str) -> None:
        """清除指定 ticker 类型的 Provider 排名缓存."""
        _invalidate_rank_cache(self, ticker_type)

    # ── 缓存管理 ────────────────────────────────────────────────────────

    def reset_cache(self) -> None:
        """清空进程级缓存（用于测试隔离）."""
        with self._cache_lock:
            self._instance_cache.clear()
        if self._circuit is not None:
            self._circuit.reset()

    # ── 向后兼容的类方法（供测试直接调用）─────────────────────────────

    @classmethod
    def clear_registry(cls) -> None:
        """清空 Provider 类注册表（用于测试隔离）."""
        ProviderInstanceManager.clear_registry()


__all__ = [
    "DataProviderFactory",
    "FetchRetryPolicy",
    "RateLimiter",
    "_BenchResult",
    "StockMetadata",
]
