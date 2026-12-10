"""trade_krono_cli.pipeline.resource_manager.manager — ResourceManager 主类。"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, as_completed
from typing import TYPE_CHECKING

from loguru import logger

from .config import ResourceBudget
from .gpu_queue import GpuQueue
from .llm_semaphore import LlmSemaphore
from .thread_pool import _ThreadPoolWrapper

if TYPE_CHECKING:
    from collections.abc import Callable


class ResourceManager:
    """统一资源管理器。

    所有并发资源均由此处统一管理：
      · CPU 线程池   — TA 分析、数据预处理（最高 8 worker）
      · IO 线程池    — 网络请求、文件读写（最高 4 worker）
      · GPU 队列     — Kronos 推理并发控制（最高 1 任务）
      · LLM 信号量   — LLM API 并发 + 滑动窗口限流

    单例模式：通过 get_manager() 获取。
    关闭时调用 close() 释放所有资源（测试清理用）。

    向后兼容：仍支持 get_pool() 调用（内部委托给 cpu/io 池）。
    """

    def __init__(self, budget: ResourceBudget | None = None) -> None:
        self._budget = budget or ResourceBudget()
        self._cpu = _ThreadPoolWrapper("cpu", self._budget.cpu_workers)
        self._io = _ThreadPoolWrapper("io", self._budget.io_workers)
        self._gpu = GpuQueue(max_concurrency=self._budget.gpu_queue_size)
        self._llm = LlmSemaphore(
            max_concurrency=self._budget.llm_concurrency,
            min_interval=self._budget.llm_min_interval,
        )
        self._closed = False

    # ── 提交接口 ─────────────────────────────────────────────────────────────

    def submit(self, category: str, fn: Callable, *args, **kwargs) -> Future:
        """提交任务到指定资源类别。

        Parameters
        ----------
        category : "cpu" | "io"
        fn       : 要执行的函数
        *args, **kwargs : 传给 fn 的参数

        Returns
        -------
        concurrent.futures.Future

        """
        if category == "cpu":
            return self._cpu.submit(fn, *args, **kwargs)
        if category == "io":
            return self._io.submit(fn, *args, **kwargs)
        msg = f"未知资源类别: {category!r}（支持: cpu, io）"
        raise ValueError(msg)

    def submit_cpu(self, fn: Callable, *args, **kwargs) -> Future:
        """提交 CPU-bound 任务（TA 分析、数据预处理）。"""
        return self._cpu.submit(fn, *args, **kwargs)

    def submit_io(self, fn: Callable, *args, **kwargs) -> Future:
        """提交 IO-bound 任务（网络请求、文件读写）。"""
        return self._io.submit(fn, *args, **kwargs)

    def run_parallel(
        self,
        callables: list[Callable],
        *,
        timeout: float | None = None,
    ) -> list:
        """并行执行多个无参 callable，收集结果。

        异常被捕获并转为 None 返回，不中断其他任务。
        """
        if not callables:
            return []
        futures: dict[Future, int] = {}
        for i, fn in enumerate(callables):
            fut = self._cpu.submit(fn)
            futures[fut] = i
        results: list = [None] * len(callables)
        for fut in as_completed(futures, timeout=timeout):
            idx = futures[fut]
            try:
                results[idx] = fut.result()
            except Exception as e:
                logger.warning(f"⚠️  任务 {idx} 异常: {e}")
                results[idx] = None
        return results

    # ── GPU 接口 ─────────────────────────────────────────────────────────────

    @property
    def gpu(self) -> GpuQueue:
        """GPU 推理队列。同步和异步上下文均可用。"""
        return self._gpu

    def gpu_enter(self) -> None:
        """获取 GPU 推理许可（同步，阻塞直到有空位）。"""
        self._gpu.acquire()

    def gpu_exit(self) -> None:
        """释放 GPU 推理许可。"""
        self._gpu.release()

    # ── LLM 接口 ─────────────────────────────────────────────────────────────

    @property
    def llm(self) -> LlmSemaphore:
        """LLM API 并发信号量（含滑动窗口限流）。"""
        return self._llm

    # ── 状态查询 ─────────────────────────────────────────────────────────────

    def stats(self) -> dict:
        """返回所有资源的使用状态。"""
        return {
            "budget": {
                "cpu_workers": self._budget.cpu_workers,
                "io_workers": self._budget.io_workers,
                "gpu_queue_size": self._budget.gpu_queue_size,
                "llm_concurrency": self._budget.llm_concurrency,
                "llm_min_interval_sec": self._budget.llm_min_interval,
            },
            "gpu": self._gpu.stats(),
            "llm": self._llm.stats(),
            "closed": self._closed,
        }

    def describe(self) -> str:
        """返回人类可读的资源配置描述。"""
        b = self._budget
        return (
            f"ResourceManager(config={b.cpu_workers}CPU/"
            f"{b.io_workers}IO/{b.gpu_queue_size}GPU/"
            f"{b.llm_concurrency}LLM/{b.llm_min_interval}s)"
        )

    # ── 生命周期 ─────────────────────────────────────────────────────────────

    def close(self) -> None:
        """关闭所有线程池，释放所有资源。"""
        if self._closed:
            return
        self._closed = True
        self._cpu.shutdown(wait=True)
        self._io.shutdown(wait=True)
        logger.info("🧹 ResourceManager 已关闭")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


__all__ = [
    "ResourceManager",
]
