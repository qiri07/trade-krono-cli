#!/usr/bin/env python3
"""trade_krono_cli/pipeline/resource_manager.py — 统一资源管理器（向后兼容薄 shim）。

实际实现已拆分至 trade_krono_cli/pipeline/resource_manager/ 包；
本文件仅保留模块级名称绑定，以保持
`from trade_krono_cli.pipeline.resource_manager import ...` 与测试
monkeypatch 契约。
"""

from __future__ import annotations

from trade_krono_cli.pipeline.resource_manager import (  # noqa: F401
    GpuQueue,
    LlmSemaphore,
    ResourceBudget,
    ResourceManager,
    _ThreadPoolWrapper,
    clear_manager,
    clear_pool_singleton,
    get_manager,
    get_pool,
)

__all__ = [
    "GpuQueue",
    "LlmSemaphore",
    "ResourceBudget",
    "ResourceManager",
    "_ThreadPoolWrapper",
    "clear_manager",
    "clear_pool_singleton",
    "get_manager",
    "get_pool",
]
