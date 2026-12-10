"""trade_krono_cli.pipeline.resource_manager.thread_pool — 线程池包装器（懒初始化）。"""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable


class _ThreadPoolWrapper:
    """懒初始化 ThreadPoolExecutor 包装器。"""

    __slots__ = ("_lock", "_name", "_pool", "_workers")

    def __init__(self, name: str, workers: int) -> None:
        self._name = name
        self._workers = workers
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()

    @property
    def pool(self) -> ThreadPoolExecutor:
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = ThreadPoolExecutor(
                        max_workers=self._workers,
                        thread_name_prefix=self._name,
                    )
                    logger.debug(f"🧵 {self._name} 线程池已创建 ({self._workers} workers)")
        return self._pool

    def submit(self, fn: Callable, *args, **kwargs) -> Future:
        return self.pool.submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = True) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=wait)
            logger.debug(f"🧹 {self._name} 线程池已关闭")
            self._pool = None


__all__ = [
    "_ThreadPoolWrapper",
]
