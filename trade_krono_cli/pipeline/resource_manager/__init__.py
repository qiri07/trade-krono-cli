"""trade_krono_cli.pipeline.resource_manager — 统一资源管理器（包）。

从单文件拆分：
  - config：ResourceBudget 配置类
  - gpu_queue：GpuQueue GPU 推理并发控制
  - llm_semaphore：LlmSemaphore LLM API 并发 + 滑动窗口限流
  - thread_pool：_ThreadPoolWrapper 线程池包装器
  - manager：ResourceManager 主类
  - singleton：get_manager / clear_manager / get_pool / clear_pool_singleton

shim 文件 trade_krono_cli/pipeline/resource_manager.py 仅保留模块级名称绑定，
以保持 `from trade_krono_cli.pipeline.resource_manager import ...` 与测试
monkeypatch 契约。
"""

from __future__ import annotations

from .config import ResourceBudget  # noqa: F401
from .gpu_queue import GpuQueue  # noqa: F401
from .llm_semaphore import LlmSemaphore  # noqa: F401
from .manager import ResourceManager  # noqa: F401
from .singleton import clear_manager, clear_pool_singleton, get_manager, get_pool  # noqa: F401
from .thread_pool import _ThreadPoolWrapper  # noqa: F401

__all__ = [
    "ResourceBudget",
    "GpuQueue",
    "LlmSemaphore",
    "ResourceManager",
    "get_manager",
    "clear_manager",
    "get_pool",
    "clear_pool_singleton",
    "_ThreadPoolWrapper",
]
