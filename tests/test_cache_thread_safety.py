"""trade_krono_cli.cache.base 多线程并发与连接生命周期测试。

覆盖：
  - 多线程并发 set_kline / get_kline 不崩溃、读取数据一致
  - Cache.close() 仅关闭当前线程连接，不中断其他线程正在使用的连接
    （修复跨线程误关 SQLite 连接导致 "Database object is already closed" 的缺陷）

所有缓存路由到 pytest 隔离的临时目录（conftest 已通过
TRADING_KRONO_CACHE_DIR 路由），不写入生产数据库，不触发真实网络。
"""

from __future__ import annotations

import threading
import time

import pandas as pd

from trade_krono_cli.cache.base import Cache
from trade_krono_cli.cache.kline import KlineCache


def _make_df(base: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamps": pd.date_range("2026-08-01", periods=5, freq="D"),
            "open": [base + i for i in range(5)],
            "high": [base + 2 + i for i in range(5)],
            "low": [base - 2 + i for i in range(5)],
            "close": [base + 1 + i for i in range(5)],
            "volume": [1e6] * 5,
            "amount": [1e8] * 5,
        }
    )


def _worker(
    cache: Cache,
    ticker: str,
    results: list[int],
    errors: list[str],
    stop: threading.Event,
) -> None:
    """单线程反复写入并读取同一只股票的 K 线，收集异常供主线程断言。"""
    kline = KlineCache(cache)
    while not stop.is_set():
        try:
            df = _make_df(hash(ticker) % 1000)
            kline.set_kline(ticker, "2026-08-01", "2026-08-05", "d", df, ttl=86400.0)
            out = kline.get_kline(ticker, "2026-08-01", "2026-08-05", "d")
            if out is not None:
                results.append(int(len(out)))
        except Exception as exc:  # noqa: BLE001 - 收集线程内异常，由主线程统一断言
            errors.append(repr(exc))
        time.sleep(0.001)


class TestCacheThreadSafety:
    def test_concurrent_read_write_no_crash(self) -> None:
        cache = Cache()
        try:
            results: list[int] = []
            errors: list[str] = []
            stop = threading.Event()

            threads = [
                threading.Thread(
                    target=_worker,
                    args=(cache, f"sh.600{i:03d}", results, errors, stop),
                    daemon=True,
                )
                for i in range(5)
            ]
            for t in threads:
                t.start()
            time.sleep(0.5)
            stop.set()
            for t in threads:
                t.join(timeout=5)

            assert not errors, f"并发读写出现异常: {errors}"
            assert results, "并发读写未产生任何成功读取"
            assert all(n == 5 for n in results), f"读取行数不一致: {set(results)}"
        finally:
            cache.close()

    def test_close_only_closes_current_thread_connection(self) -> None:
        """close() 仅关闭当前线程连接，不中断其他线程进行中的读写。"""
        cache = Cache()
        try:
            # 主线程先建立自己的连接并验证可用
            cache._conn.execute("SELECT 1")

            other_errors: list[str] = []
            stop = threading.Event()

            def other_worker() -> None:
                kline = KlineCache(cache)
                while not stop.is_set():
                    try:
                        df = _make_df(1.0)
                        kline.set_kline("sz.000001", "2026-08-01", "2026-08-05", "d", df, ttl=86400.0)
                        out = kline.get_kline("sz.000001", "2026-08-01", "2026-08-05", "d")
                        if out is None:
                            other_errors.append("get_kline 返回 None")
                    except Exception as exc:  # noqa: BLE001 - 同上
                        other_errors.append(repr(exc))
                    time.sleep(0.001)

            t = threading.Thread(target=other_worker, daemon=True)
            t.start()
            time.sleep(0.2)

            # 主线程 close：只应关闭主线程自己的连接，不影响 worker 线程
            cache.close()

            # 给 worker 一点时间继续运行，验证未被跨线程 close 中断
            time.sleep(0.3)
            stop.set()
            t.join(timeout=5)

            assert not other_errors, (
                "其他线程在主线程 close 后出现异常，疑似连接被跨线程误关: "
                f"{other_errors}"
            )
        finally:
            pass

    def test_repeated_close_idempotent_after_concurrent_use(self) -> None:
        cache = Cache()
        try:
            errors: list[str] = []
            stop = threading.Event()

            def worker() -> None:
                kline = KlineCache(cache)
                while not stop.is_set():
                    try:
                        kline.set_kline(
                            "sh.600000",
                            "2026-08-01",
                            "2026-08-05",
                            "d",
                            _make_df(10.0),
                            ttl=86400.0,
                        )
                    except Exception as exc:  # noqa: BLE001 - 同上
                        errors.append(repr(exc))
                    time.sleep(0.001)

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            time.sleep(0.2)

            # 连续多次 close，均不应抛异常，也不应中断 worker
            cache.close()
            cache.close()
            cache.close()

            time.sleep(0.2)
            stop.set()
            t.join(timeout=5)

            assert not errors, f"连续 close 期间 worker 出现异常: {errors}"
        finally:
            pass
