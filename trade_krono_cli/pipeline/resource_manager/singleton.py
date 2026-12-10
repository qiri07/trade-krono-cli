"""trade_krono_cli.pipeline.resource_manager.singleton — 模块级单例管理。"""

from __future__ import annotations

import threading

from .manager import ResourceManager

_manager: ResourceManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> ResourceManager:
    """获取全局 ResourceManager 单例。

    所有资源访问应通过此函数，禁止各模块自行创建线程池或信号量。
    """
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = ResourceManager()
    return _manager


def clear_manager() -> None:
    """清除单例，用于测试隔离。"""
    global _manager
    if _manager is not None:
        _manager.close()
    _manager = None


# ── 向后兼容 ──────────────────────────────────────────────────────────────────


def get_pool() -> ResourceManager:
    """向后兼容：返回 ResourceManager 实例。

    ResourceManager 提供与 ResourcePool 兼容的接口：
      .submit_cpu() / .submit_io() / .run_parallel() / .close()
    """
    return get_manager()


def clear_pool_singleton() -> None:
    """向后兼容：调用 clear_manager()。"""
    clear_manager()


__all__ = [
    "get_manager",
    "clear_manager",
    "get_pool",
    "clear_pool_singleton",
]
