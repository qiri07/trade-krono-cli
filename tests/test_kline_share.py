"""tests for scripts._utils.kline_share — tail_rows 截取与并发读取。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import kline_share


def _make_df(n: int) -> pd.DataFrame:
    """构造 n 行合成日线（timestamps 升序）。"""
    return pd.DataFrame(
        {
            "timestamps": pd.date_range("2026-01-01", periods=n, freq="D"),
            "close": [10.0 + i * 0.1 for i in range(n)],
            "volume": [1000.0 + i for i in range(n)],
            "amount": [1e6 + i for i in range(n)],
        }
    )


class TestTailRows:
    """tail_rows：仅保留最后 N 行（日期截断先执行）。"""

    def setup_method(self) -> None:
        kline_share.clear_cache()

    def teardown_method(self) -> None:
        kline_share.clear_cache()

    def test_tail_rows_truncates(self, monkeypatch) -> None:
        """tail_rows=60 从 200 行中取最后 60 行。"""
        df = _make_df(200)
        monkeypatch.setattr(
            kline_share,
            "_load_from_sqlite",
            lambda norm, db: df.copy(),
        )
        out = kline_share.get_kline_cached("sh.600519", None, None, tail_rows=60)
        assert out is not None
        assert len(out) == 60
        # 尾部语义：最后一行的 close 与全量一致
        assert out["close"].iloc[-1] == df["close"].iloc[-1]
        # 首行是原第 141 行
        assert out["close"].iloc[0] == df["close"].iloc[140]

    def test_tail_rows_with_date_str(self, monkeypatch) -> None:
        """date_str 截断先执行，再截尾部（date < 尾部窗口时返回更少行）。"""
        df = _make_df(200)
        monkeypatch.setattr(
            kline_share,
            "_load_from_sqlite",
            lambda norm, db: df.copy(),
        )
        out = kline_share.get_kline_cached(
            "sh.600519", None, "2026-06-01", tail_rows=60
        )
        # 2026-01-01 起 200 天 → 2026-06-01 约第 151 行，截尾后 <= 60
        assert out is not None
        assert len(out) <= 60
        assert out["timestamps"].iloc[-1] <= pd.Timestamp("2026-06-01")

    def test_tail_rows_none_keeps_full(self, monkeypatch) -> None:
        monkeypatch.setattr(
            kline_share,
            "_load_from_sqlite",
            lambda norm, db: _make_df(50),
        )
        out = kline_share.get_kline_cached("sh.600519", None, None)
        assert len(out) == 50

    def test_cache_not_polluted_by_tail(self, monkeypatch) -> None:
        """tail_rows 截取不污染缓存：再次全量读取仍返回全量。"""
        df = _make_df(100)
        monkeypatch.setattr(
            kline_share,
            "_load_from_sqlite",
            lambda norm, db: df.copy(),
        )
        kline_share.get_kline_cached("sh.600519", None, None, tail_rows=10)
        out = kline_share.get_kline_cached("sh.600519", None, None)
        assert len(out) == 100


class TestConcurrentReads:
    """多线程并发读取：锁外 SQLite 读不串行化，结果确定性。"""

    def setup_method(self) -> None:
        kline_share.clear_cache()

    def teardown_method(self) -> None:
        kline_share.clear_cache()

    def test_concurrent_same_ticker(self, monkeypatch) -> None:
        """并发读同一 ticker：缓存双检去重，8 线程全部拿到数据。"""
        df = _make_df(100)
        calls = {"n": 0}
        lock = threading.Lock()

        def _fake_load(norm: str, db: object | None) -> pd.DataFrame:
            with lock:
                calls["n"] += 1
            return df.copy()

        monkeypatch.setattr(kline_share, "_load_from_sqlite", _fake_load)
        results: list[pd.DataFrame] = []
        barrier = threading.Barrier(8)

        def _worker() -> None:
            barrier.wait()
            results.append(kline_share.get_kline_cached("sh.600519", None, None))

        threads = [threading.Thread(target=_worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(results) == 8
        assert all(r is not None and len(r) == 100 for r in results)
        # 8 线程同时未命中：至少 1 次加载（双检允许少量重复加载）
        assert calls["n"] >= 1

    def test_concurrent_distinct_tickers(self, monkeypatch) -> None:
        """并发读不同 ticker：互不干扰，各自命中缓存。"""
        monkeypatch.setattr(
            kline_share,
            "_load_from_sqlite",
            lambda norm, db: _make_df(30),
        )
        results: dict[str, pd.DataFrame] = {}

        def _worker(ticker: str) -> None:
            results[ticker] = kline_share.get_kline_cached(ticker, None, None)

        from concurrent.futures import ThreadPoolExecutor

        tickers = [f"sh.60{i:04d}" for i in range(20)]
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(_worker, tickers))
        assert set(results) == set(tickers)
        assert all(len(df) == 30 for df in results.values())
