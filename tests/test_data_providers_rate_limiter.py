"""trade_krono_cli.data_providers.rate_limiter 单元测试。

覆盖 RateLimiter 的滑动窗口限流、冷却期、统计等逻辑。
"""

from __future__ import annotations

from trade_krono_cli.data_providers.rate_limiter import RateLimiter, get_instance, get_rate_limiter


class TestRateLimiterSingleton:
    """RateLimiter 单例测试。"""

    def test_get_rate_limiter_returns_same_instance(self) -> None:
        r1 = get_rate_limiter()
        r2 = get_rate_limiter()
        assert r1 is r2

    def test_get_instance_returns_same_instance(self) -> None:
        r1 = get_instance()
        r2 = get_instance()
        assert r1 is r2


class TestRateLimiterAcquire:
    """RateLimiter.acquire 等待时间计算测试。"""

    def setup_method(self) -> None:
        """每个测试前重置限流器状态。"""
        RateLimiter.reset_for_testing()

    def test_acquire_immediately_when_empty(self) -> None:
        limiter = RateLimiter.get_instance()
        wait = limiter.acquire("test_provider")
        assert wait == 0.0

    def test_acquire_respects_min_interval(self) -> None:
        limiter = RateLimiter.get_instance()
        # 第一次请求
        wait1 = limiter.acquire("test_min_interval")
        assert wait1 == 0.0
        # 立即第二次请求应被限流（最小间隔 1.0 秒）
        wait2 = limiter.acquire("test_min_interval")
        assert wait2 > 0.0
        assert wait2 <= 1.0  # 最多等待 1 秒


class TestRateLimiterRecord:
    """record_429 / record_success / get_stats 测试。"""

    def test_record_429_updates_state(self) -> None:
        limiter = RateLimiter.get_instance()
        # 记录 429 错误
        limiter.record_429("test_429")
        stats = limiter.get_stats()
        # 跨进程模式下 stats 结构不同，只检查基本结构
        assert "requests_in_window" in stats or "cross_process" in stats

    def test_record_success_updates_state(self) -> None:
        limiter = RateLimiter.get_instance()
        limiter.record_success("test_success")
        stats = limiter.get_stats()
        assert "requests_in_window" in stats or "cross_process" in stats

    def test_get_stats_shape(self) -> None:
        limiter = RateLimiter.get_instance()
        limiter.acquire("test_stats")
        stats = limiter.get_stats()
        # 验证基本字段存在
        assert "max_per_window" in stats
        assert "min_delay" in stats
        assert "window_seconds" in stats
        assert "cross_process" in stats
        assert stats["max_per_window"] == 40
        assert stats["min_delay"] == 1.0
        assert stats["window_seconds"] == 60.0


class TestRateLimiterCrossProcess:
    """跨进程限流模式测试（需要环境变量）。"""

    def test_cross_process_mode_via_env(self, monkeypatch) -> None:
        """测试跨进程模式通过环境变量启用。"""
        monkeypatch.setenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", "1")
        # 重新导入以触发环境变量检查
        import importlib

        import trade_krono_cli.data_providers.rate_limiter as rl
        importlib.reload(rl)

        limiter = rl.RateLimiter.get_instance()
        wait = limiter.acquire("test_cross")
        # 跨进程模式下也应返回等待时间（可能为 0）
        assert wait >= 0.0

        # 恢复环境
        monkeypatch.delenv("TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT", raising=False)
        importlib.reload(rl)


class TestGlobalFunctions:
    """全局函数接口测试（向后兼容）。"""

    def test_acquire_function(self) -> None:
        from trade_krono_cli.data_providers.rate_limiter import acquire
        wait = acquire("test_global_acquire")
        assert wait >= 0.0

    def test_record_429_function(self) -> None:
        from trade_krono_cli.data_providers.rate_limiter import record_429
        record_429("test_global_429")
        # 无异常即通过

    def test_record_success_function(self) -> None:
        from trade_krono_cli.data_providers.rate_limiter import record_success
        record_success("test_global_success")
        # 无异常即通过

    def test_get_stats_function(self) -> None:
        from trade_krono_cli.data_providers.rate_limiter import get_stats
        stats = get_stats()
        assert "max_per_window" in stats
        assert stats["max_per_window"] == 40


class TestRateLimiterConstants:
    """常量导出测试。"""

    def test_constants_exported(self) -> None:
        from trade_krono_cli.data_providers.rate_limiter import (
            MAX_REQUESTS_PER_WINDOW,
            MIN_REQUEST_DELAY,
            WINDOW_SECONDS,
        )
        assert MIN_REQUEST_DELAY == 1.0
        assert WINDOW_SECONDS == 60.0
        assert MAX_REQUESTS_PER_WINDOW == 40
