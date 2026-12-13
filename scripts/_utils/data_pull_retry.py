"""scripts._utils.data_pull_retry — 统一数据拉取超时重试。

为 akshare / curl 等网络接口调用提供指数退避重试能力：
  - 捕获 akshare 异常、HTTP 超时、JSON 解析失败、连接中断
  - 指数退避：base_delay * 2^(attempt-1)，上限 max_delay
  - 每次重试记录 debug 日志，耗尽后记录 warning 日志

用法：
    @retry_on_failure(max_attempts=3, base_delay=2.0, max_delay=30.0)
    def fetch_something(ticker: str) -> dict:
        ...
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any, TypeVar

from loguru import logger

F = TypeVar("F", bound=Callable[..., Any])


def retry_on_failure(
    max_attempts: int = 3,
    base_delay: float = 2.0,
    max_delay: float = 30.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (
        Exception,
    ),
) -> Callable[[F], F]:
    """函数级重试装饰器，指数退避。

    Args:
        max_attempts: 最大尝试次数（含首次，缺省 3）。
        base_delay: 基础等待秒数（缺省 2s）。
        max_delay: 单次等待上限秒数（缺省 30s）。
        retryable_exceptions: 可重试的异常类型元组，缺省捕获全部 Exception。

    Returns:
        被包装后的函数，最终失败时抛出最后一次异常。
    """

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: BaseException | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as exc:
                    last_exc = exc
                    if attempt < max_attempts:
                        delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
                        logger.debug(
                            f"{func.__name__} 第 {attempt} 次失败 ({type(exc).__name__}: {exc}), "
                            f"{delay}s 后重试 ({attempt}/{max_attempts})"
                        )
                        time.sleep(delay)
                    else:
                        logger.warning(
                            f"{func.__name__} 耗尽 {max_attempts} 次重试仍失败: {exc}"
                        )
            assert last_exc is not None
            raise last_exc

        return wrapper  # type: ignore[return-value]

    return decorator


__all__ = ["retry_on_failure"]
