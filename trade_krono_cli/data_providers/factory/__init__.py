"""data_providers.factory — 数据源工厂 + 自动降级路由（兼容 shim）。

核心 `DataProviderFactory` 已拆至 `.core`，熔断 / 基准 / 重试 / 实例管理保持在
sibling 模块 `factory_circuit` / `factory_benchmark` / `factory_retry` /
`factory_providers`。本模块保留 `trade_krono_cli.data_providers.factory` 的导入
路径，所有公开名称重新导出，现有 `from trade_krono_cli.data_providers.factory import ...`
不做任何改动即可继续工作。

模块级单例 `get_data_factory` / `reset_data_factory` 保留在此处（而非 .core），以便
测试可 patch `trade_krono_cli.data_providers.factory.get_settings` 与
`factory.get_data_factory`。
"""

from __future__ import annotations

import threading

from loguru import logger

from trade_krono_cli.config import get_settings
from trade_krono_cli.data_providers.benchmark import _BenchResult  # noqa: F401
from trade_krono_cli.data_providers.factory_retry import (  # noqa: F401
    FetchRetryPolicy,
    fetch_kline_with_retry,
)
from trade_krono_cli.data_providers.rate_limiter import RateLimiter  # noqa: F401

from ._chain import default_fallbacks as _default_fallbacks
from .core import DataProviderFactory  # noqa: F401

# 模块级单例：保留在 shim 中，使 get_data_factory 闭包所用的 get_settings
# 能被 patch `factory.get_settings` 拦截。
_factory_instance: DataProviderFactory | None = None
_factory_lock = threading.Lock()


def get_data_factory() -> DataProviderFactory:
    """获取全局 DataProviderFactory 单例。
    自动从 Settings 读取 primary / fallbacks 配置。

    ``AKSHARE_ENABLED`` / ``MOOTDX_ENABLED`` / ``TONGHUASHUN_ENABLED`` 为 false 时，
    对应数据源会从主源与降级链中剔除。
    """
    global _factory_instance
    if _factory_instance is None:
        with _factory_lock:
            if _factory_instance is None:
                s = get_settings()
                primary = getattr(s, "data_provider", "baostock")
                fallback_str = getattr(s, "data_fallback", "")
                if fallback_str:
                    fallbacks = [x.strip() for x in fallback_str.split(",") if x.strip()]
                else:
                    fallbacks = list(_default_fallbacks())
                disabled = {
                    name
                    for name, enabled in (
                        ("akshare", getattr(s, "akshare_enabled", True)),
                        ("mootdx", getattr(s, "mootdx_enabled", True)),
                        ("tonghuashun", getattr(s, "tonghuashun_enabled", True)),
                    )
                    if not enabled
                }
                if disabled:
                    fallbacks = [f for f in fallbacks if f not in disabled]
                    if primary in disabled:
                        logger.warning(f"⚠️ 主数据源 {primary} 已被禁用，改用备用源")
                        primary = fallbacks[0] if fallbacks else "baostock"
                    logger.info(f"数据源开关生效，已禁用: {', '.join(sorted(disabled))}")
                _factory_instance = DataProviderFactory(
                    primary=primary,
                    fallbacks=fallbacks,
                )
    return _factory_instance


def reset_data_factory() -> None:
    """重置全局工厂单例（用于测试隔离）."""
    global _factory_instance
    with _factory_lock:
        _factory_instance = None
    DataProviderFactory._instance_cache.clear()
    DataProviderFactory._PROVIDER_REGISTRY.clear()
    DataProviderFactory._rank_cache.clear()


__all__ = [
    "DataProviderFactory",
    "FetchRetryPolicy",
    "fetch_kline_with_retry",
    "RateLimiter",
    "_BenchResult",
    "get_data_factory",
    "reset_data_factory",
    "get_settings",
]
