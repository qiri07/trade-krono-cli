"""trade_krono_cli.pipeline.resource_manager.gpu_queue — GPU 推理并发控制。"""

from __future__ import annotations

import threading
import time

from loguru import logger
from typing_extensions import Self


class GpuQueue:
    """GPU 推理并发控制。

    同步 API（供 KronosSession / KronosRunner 使用）：
        with manager.gpu():
            result = run_gpu_inference(...)

    异步 API（供未来 async 场景使用）：
        async with manager.gpu():
            result = await run_gpu_inference(...)

    设备为 CPU 时，acquire/release 均为 no-op（零开销）。
    """

    def __init__(self, max_concurrency: int = 1) -> None:
        self._max = max_concurrency
        self._lock = threading.Lock()
        self._in_flight = 0
        self._total_acquired = 0
        self._total_rejected = 0

    @property
    def in_flight(self) -> int:
        """当前正在使用的 GPU 推理任务数。"""
        with self._lock:
            return self._in_flight

    @property
    def max_concurrency(self) -> int:
        """GPU 最大并发数。"""
        return self._max

    def acquire(self) -> None:
        """获取 GPU 推理许可（同步，阻塞直到有空位）。

        当同时有 max_concurrency 个推理任务在运行时阻塞等待。
        """
        while True:
            with self._lock:
                if self._in_flight < self._max:
                    self._in_flight += 1
                    self._total_acquired += 1
                    return
                current = self._in_flight
            # 满负荷，短暂休眠后重试
            logger.warning(f"⚠️  GPU 推理已满负荷 ({current}/{self._max})，等待释放")
            time.sleep(0.05)

    def release(self) -> None:
        """释放 GPU 推理许可。"""
        with self._lock:
            if self._in_flight > 0:
                self._in_flight -= 1

    def __enter__(self) -> Self:
        self.acquire()
        return self

    def __exit__(self, *args) -> None:
        self.release()

    async def __aenter__(self) -> Self:
        self.acquire()
        return self

    async def __aexit__(self, *args) -> None:
        self.release()

    def stats(self) -> dict:
        return {
            "in_flight": self._in_flight,
            "max_concurrency": self._max,
            "total_acquired": self._total_acquired,
        }


__all__ = [
    "GpuQueue",
]
