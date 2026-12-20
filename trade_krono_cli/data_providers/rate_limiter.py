"""数据源全局限流器 - 支持进程内和跨进程模式。

Nemotron API 限流参考：
- 60 秒内最多 40 次请求
- 相邻请求最小间隔 1.0 秒

本模块提供滑动窗口限流，所有数据源 Provider 都应在每次请求前调用 acquire()，
支持进程内 (threading.Lock) 与跨进程 (fcntl 文件锁 + JSON 状态文件) 两种模式。

跨进程模式由环境变量 TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT=1 启用，
flow_runner 以独立子进程执行 step 时会自动设置该变量。
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

# 限流参数 (默认配置：60秒内 ≤40 次请求，最小间隔 1.0 秒)
MIN_REQUEST_DELAY: float = 1.0  # 相邻请求最小间隔（秒）
WINDOW_SECONDS: float = 60.0  # 滑动窗口大小（秒）
MAX_REQUESTS_PER_WINDOW: int = 40  # 每窗口最大请求数

# 跨进程状态文件路径
_RATE_STATE_DIR: Path = Path("outputs/cache/.rate_state")
_RATE_STATE_FILE: Path = _RATE_STATE_DIR / "rate_state.json"

# 模块级状态（线程安全，进程内使用）
_lock = threading.Lock()
_request_log: deque[float] = deque()

# 跨进程状态（跨进程模式下使用）
_cross_process_lock: threading.Lock | None = None
_cross_process_timestamps: list[float] | None = None
# 熔断器：每个 Provider 的连续失败计数（跨进程持久化）
_cross_process_failure_counts: dict[str, int] | None = None
# 熔断器：触发熔断的连续失败阈值
CIRCUIT_BREAKER_THRESHOLD: int = 3
# 熔断冷却时长（秒）
CIRCUIT_COOLDOWN_SECONDS: float = 300.0


class RateLimiter:
    """全局限流器单例类。

    提供进程内和跨进程两种限流模式：
    - 进程内：使用 threading.Lock + module-level deque
    - 跨进程：使用 fcntl 文件锁 + 共享 JSON 状态文件

    跨进程模式由环境变量 TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT=1 启用，
    flow_runner 以独立子进程执行 step 时会自动设置该变量。
    """

    _instance: RateLimiter | None = None
    _lock = threading.Lock()

    def __new__(cls) -> RateLimiter:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._in_process_lock = threading.Lock()
        self._request_log: deque[float] = deque()
        self._cross_process_lock: threading.Lock | None = None

    @classmethod
    def get_instance(cls) -> RateLimiter:
        """获取全局限流器单例。"""
        return cls()

    @classmethod
    def reset_for_testing(cls) -> None:
        """重置单例状态（仅用于测试）。"""
        with cls._lock:
            if cls._instance is not None:
                cls._instance._request_log.clear()
            # 同时清理模块级状态
            global _request_log
            _request_log.clear()
            # 清理跨进程状态文件
            if _RATE_STATE_FILE.exists():
                try:
                    _RATE_STATE_FILE.unlink()
                except OSError:
                    pass

    def acquire(self, provider: str = "default") -> float:
        """获取请求许可，返回需要等待的秒数(0.0 表示可立即请求)。

        调用方应在请求前调用此方法，根据返回值决定是否等待。

        Args:
            provider: Provider 名称，用于区分不同数据源的计数
               （跨进程模式下 provider 目前仅作记录，实际使用共享计数器）。

        Returns:
            需要等待的秒数，0.0 表示可立即请求
        """
        cross_process = os.getenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", "0") == "1"
        now = time.monotonic()

        if cross_process:
            return self._acquire_cross_process(provider, now)
        else:
            return self._acquire_in_process(now)

    def _acquire_in_process(self, now: float) -> float:
        """进程内限流：使用 threading.Lock + instance-level deque。

        规则1：60秒内请求数 < MAX_REQUESTS_PER_WINDOW（40）
        规则2：距上次请求 >= MIN_REQUEST_DELAY（1.0 秒）
        """
        with self._in_process_lock:
            # 清理窗口外的记录
            cutoff = now - WINDOW_SECONDS
            while self._request_log and self._request_log[0] <= cutoff:
                self._request_log.popleft()

            # 规则1：检查窗口内请求数
            if len(self._request_log) >= MAX_REQUESTS_PER_WINDOW:
                oldest = self._request_log[0]
                wait_time = oldest + WINDOW_SECONDS - now
                if wait_time > 0:
                    return wait_time

            # 规则2：检查最小间隔
            last_request = self._request_log[-1] if self._request_log else 0.0
            elapsed = now - last_request
            if elapsed < MIN_REQUEST_DELAY:
                return MIN_REQUEST_DELAY - elapsed

            # 记录请求时间
            self._request_log.append(now)
            return 0.0

    def _ensure_rate_state_dir(self) -> None:
        """确保跨进程状态目录存在。"""
        _RATE_STATE_DIR.mkdir(parents=True, exist_ok=True)

    def _load_rate_state(self) -> list[float]:
        """从共享状态文件加载时间戳列表。

        返回已过滤的、在窗口内的时间戳列表（升序）。
        """
        if not _RATE_STATE_FILE.exists():
            return []
        try:
            with open(_RATE_STATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            return data.get("timestamps", [])
        except (json.JSONDecodeError, OSError):
            return []

    def _save_rate_state(self, timestamps: list[float]) -> None:
        """将时间戳列表保存到共享状态文件。

        仅保留在窗口内的时间戳，避免文件无限膨胀。
        """
        now = time.time()
        cutoff = now - WINDOW_SECONDS
        recent = [t for t in timestamps if t > cutoff]
        try:
            with open(_RATE_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"timestamps": recent}, f)
        except OSError:
            pass

    def _get_cross_process_lock(self) -> threading.Lock:
        """获取或创建跨进程锁单例。"""
        if self._cross_process_lock is None:
            self._cross_process_lock = threading.Lock()
        return self._cross_process_lock

    def _acquire_cross_process(self, provider: str, now: float) -> float:
        """跨进程限流：使用 fcntl 文件锁 + 共享 JSON 状态文件。

        确保所有以独立子进程执行的 step 共享同一请求计数器，
        严格遵守 40 次/60秒 的全局限流，避免触发服务端 429。
        """
        self._ensure_rate_state_dir()
        lock_fd = os.open(str(_RATE_STATE_FILE), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            while True:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX)
                    try:
                        # 加载并清理窗口外的记录
                        timestamps = self._load_rate_state()
                        cutoff = now - WINDOW_SECONDS
                        timestamps = [t for t in timestamps if t > cutoff]

                        # 计算需要等待的时间
                        wait_time = 0.0
                        if len(timestamps) >= MAX_REQUESTS_PER_WINDOW:
                            oldest = timestamps[0]
                            wait_time = oldest + WINDOW_SECONDS - now
                        elif timestamps:
                            elapsed = now - timestamps[-1]
                            if elapsed < MIN_REQUEST_DELAY:
                                wait_time = MIN_REQUEST_DELAY - elapsed

                        if wait_time > 0:
                            # 先释放锁再睡眠，避免在持有锁时阻塞其他进程
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                            time.sleep(wait_time)
                            continue
                        else:
                            # 记录本次请求
                            timestamps.append(now)
                            self._save_rate_state(timestamps)
                            return 0.0
                    finally:
                        with suppress(OSError):
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                finally:
                    os.close(lock_fd)
                    # 重新打开文件以保持描述符有效
                    lock_fd = os.open(str(_RATE_STATE_FILE), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError:
            # 极端情况下的退回：进程内限流
            return self._acquire_in_process(now)

    def record_429(self, provider: str = "default") -> None:
        """记录 429 限流错误，触发冷却期（跨进程模式下更新共享状态）。

        调用后，该时间戳将被计入跨进程计数器，触发相应冷却。
        """
        cross_process = os.getenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", "0") == "1"
        if cross_process:
            self._ensure_rate_state_dir()
            lock_fd = os.open(str(_RATE_STATE_FILE), os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                try:
                    timestamps = self._load_rate_state()
                    timestamps.append(now := time.time())
                    # 只保留窗口内记录
                    cutoff = now - WINDOW_SECONDS
                    timestamps = [t for t in timestamps if t > cutoff]
                    self._save_rate_state(timestamps)
                finally:
                    with suppress(OSError):
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)
        else:
            with self._in_process_lock:
                self._request_log.append(time.monotonic())

    def record_success(self, provider: str = "default") -> None:
        """记录成功请求，跨进程模式下更新共享状态。

        可选地缩短冷却时间（通过记录成功时间戳，下次 acquire 时
        可减少等待时间——此处简化实现，直接记录时间戳）。
        """
        cross_process = os.getenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", "0") == "1"
        if cross_process:
            self._ensure_rate_state_dir()
            lock_fd = os.open(str(_RATE_STATE_FILE), os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                try:
                    timestamps = self._load_rate_state()
                    timestamps.append(time.time())
                    # 只保留窗口内记录
                    cutoff = time.time() - WINDOW_SECONDS
                    timestamps = [t for t in timestamps if t > cutoff]
                    self._save_rate_state(timestamps)
                finally:
                    with suppress(OSError):
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)
        else:
            with self._in_process_lock:
                self._request_log.append(time.monotonic())

    def get_stats(self) -> dict:
        """获取限流统计信息（跨进程模式下读取共享状态）。

        返回：
            包含 requests_in_window、max_per_window、min_delay 等信息的字典。
        """
        cross_process = os.getenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", "0") == "1"
        if cross_process:
            try:
                timestamps = self._load_rate_state()
                now = time.time()
                cutoff = now - WINDOW_SECONDS
                recent = [t for t in timestamps if t > cutoff]
                return {
                    "requests_in_window": len(recent),
                    "max_per_window": MAX_REQUESTS_PER_WINDOW,
                    "min_delay": MIN_REQUEST_DELAY,
                    "window_seconds": WINDOW_SECONDS,
                    "cross_process": True,
                }
            except (OSError, json.JSONDecodeError):
                return {"cross_process": True, "error": "unable_to_read_state"}
        else:
            with self._in_process_lock:
                return {
                    "requests_in_window": len(self._request_log),
                    "max_per_window": MAX_REQUESTS_PER_WINDOW,
                    "min_delay": MIN_REQUEST_DELAY,
                    "window_seconds": WINDOW_SECONDS,
                    "cross_process": False,
                }


# 全局单例访问函数（保持向后兼容）
def get_rate_limiter() -> RateLimiter:
    """获取全局限流器单例（兼容旧接口）。

    返回一个可调用对象，调用 acquire(provider) 即可获取请求许可。
    """
    return RateLimiter.get_instance()


def get_instance() -> RateLimiter:
    """返回 RateLimiter 单例，便于旧代码用 rate_limiter.acquire() 语法调用。"""
    return RateLimiter.get_instance()


# 为了兼容旧代码，保留函数式接口
def acquire(provider: str = "default") -> float:
    """获取请求许可（兼容旧函数式接口）。"""
    return get_instance().acquire(provider)


def record_429(provider: str = "default") -> None:
    """记录 429 限流错误（兼容旧接口）。"""
    get_instance().record_429(provider)


def record_success(provider: str = "default") -> None:
    """记录成功请求（兼容旧接口）。"""
    get_instance().record_success(provider)


def get_stats() -> dict:
    """获取限流统计信息（兼容旧接口）。"""
    return get_instance().get_stats()


# 为了向后兼容，导出常量
__all__ = [
    "RateLimiter",
    "acquire",
    "record_429",
    "record_success",
    "get_stats",
    "get_rate_limiter",
    "get_instance",
    "MIN_REQUEST_DELAY",
    "WINDOW_SECONDS",
    "MAX_REQUESTS_PER_WINDOW",
]
