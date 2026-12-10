"""trade_krono_cli.pipeline.resource_manager.config — 资源预算配置。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceBudget:
    """资源预算配置。

    所有默认值均基于当前机器配置（Ryzen 7 4800H / 64GB / Quadro P620 4GB）。
    可通过 .env 环境变量覆盖：
      RESOURCE_CPU_WORKERS       — CPU 线程池大小（默认 8）
      RESOURCE_IO_WORKERS        — IO 线程池大小（默认 4）
      RESOURCE_GPU_QUEUE_SIZE    — GPU 推理并发数（默认 1）
      RESOURCE_LLM_CONCURRENCY   — LLM API 并发数（默认 3）
      RESOURCE_LLM_MIN_INTERVAL  — LLM 最小请求间隔（秒，默认 1.0）
    """

    cpu_workers: int = 8
    """CPU-bound 任务最大并发数（默认 8，匹配 Ryzen 7 4800H 物理核心）。"""

    io_workers: int = 4
    """IO-bound 任务最大并发数（默认 4，适合 baostock/akshare 网络延迟）。"""

    gpu_queue_size: int = 1
    """GPU 推理队列深度（默认 1，Quadro P620 4GB 显存限制）。"""

    llm_concurrency: int = 3
    """LLM API 最大并发请求数（默认 3，防 rate limit）。"""

    llm_min_interval: float = 1.0
    """LLM 请求最小间隔（秒，默认 1.0，滑动窗口限流）。"""


__all__ = [
    "ResourceBudget",
]
