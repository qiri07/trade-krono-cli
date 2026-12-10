"""trade_krono_cli.pipeline.resource_manager.llm_semaphore — LLM API 并发控制 + 滑动窗口限流。"""

from __future__ import annotations

import collections
import threading
import time

from typing_extensions import Self


class LlmSemaphore:
    """LLM API 并发控制 + 滑动窗口限流。

    并发控制：最多 N 个请求同时发送（N = llm_concurrency）。
    滑动窗口：每个 provider 在最近 min_interval 秒内最多发送 N 个请求。

    注意：实际的 HTTP 重试和 429 退避由 retry_policy 层处理，
    本模块仅负责流量整形（rate shaping），不处理网络错误。
    """

    def __init__(
        self,
        max_concurrency: int = 3,
        min_interval: float = 1.0,
    ) -> None:
        self._max_concurrency = max_concurrency
        self._min_interval = min_interval
        self._lock = threading.Lock()
        # 每个 provider 的请求时间戳队列（滑动窗口）
        self._request_log: dict[str, collections.deque] = {}
        self._total_acquired = 0
        self._total_throttled = 0

    def _check_rate_limit(self, provider: str) -> float:
        """检查指定 provider 的滑动窗口，返回需要等待的秒数。

        0.0 表示无需等待。
        """
        now = time.time()
        with self._lock:
            if provider not in self._request_log:
                self._request_log[provider] = collections.deque()
            log = self._request_log[provider]
            # 移除窗口外的旧记录
            cutoff = now - self._min_interval
            while log and log[0] < cutoff:
                log.popleft()
            # 如果窗口内已达到上限，计算需要等待的时间
            if len(log) >= self._max_concurrency:
                wait_for = log[0] + self._min_interval - now
                return max(0.0, wait_for)
            return 0.0

    def acquire(self, provider: str = "default") -> None:
        """获取 LLM 请求许可（同步，含滑动窗口限流）。

        Parameters
        ----------
        provider : LLM provider 名称（用于独立滑动窗口计数）

        """
        # 滑动窗口限流：等待直到窗口内有空间
        while True:
            wait = self._check_rate_limit(provider)
            if wait > 0:
                self._total_throttled += 1
                time.sleep(wait)
                continue
            break
        with self._lock:
            if provider not in self._request_log:
                self._request_log[provider] = collections.deque()
            self._request_log[provider].append(time.time())
            self._total_acquired += 1

    def release(self, provider: str = "default") -> None:
        """释放 LLM 请求许可。"""
        with self._lock:
            if self._request_log.get(provider):
                self._request_log[provider].popleft()

    async def __aenter__(self) -> Self:
        # 异步路径：简单 acquire（滑动窗口已在同步路径处理）
        self.acquire()
        return self

    async def __aexit__(self, *args) -> None:
        self.release()

    def stats(self) -> dict:
        return {
            "max_concurrency": self._max_concurrency,
            "min_interval_sec": self._min_interval,
            "total_acquired": self._total_acquired,
            "total_throttled": self._total_throttled,
            "active_requests": {p: len(log) for p, log in self._request_log.items()},
        }


__all__ = [
    "LlmSemaphore",
]
