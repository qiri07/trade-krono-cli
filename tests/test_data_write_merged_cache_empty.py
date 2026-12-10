"""trade_krono_cli.data._write_merged_cache 空 DataFrame 守卫测试。

验证：合并后的 K 线数据为空时，_write_merged_cache 不抛 IndexError、
不向缓存写入脏数据，直接安全返回。

使用 pytest 隔离的临时缓存目录（conftest 已通过
TRADING_KRONO_CACHE_DIR 路由），不写入生产数据库，不触发真实网络。
"""

from __future__ import annotations

import pandas as pd

from trade_krono_cli.cache.base import Cache
from trade_krono_cli.data import _write_merged_cache


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "timestamps",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "amount",
        ]
    )


def _nonempty_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamps": pd.to_datetime(["2026-08-01", "2026-08-02"]),
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [98.0, 99.0],
            "close": [101.0, 102.0],
            "volume": [1e6, 1.1e6],
            "amount": [1e8, 1.1e8],
        }
    )


class TestWriteMergedCacheEmptyGuard:
    def test_empty_dataframe_returns_without_error(self) -> None:
        cache = Cache()
        try:
            # 空 DataFrame 应直接返回，不抛 IndexError
            _write_merged_cache(
                cache,
                "sh.600519",
                _empty_df(),
                "2026-08-01",
                "2026-08-02",
                "d",
                adjustflag="1",
            )
        finally:
            cache.close()

    def test_empty_dataframe_writes_nothing(self) -> None:
        cache = Cache()
        try:
            _write_merged_cache(
                cache,
                "sh.600519",
                _empty_df(),
                "2026-08-01",
                "2026-08-02",
                "d",
                adjustflag="1",
            )
            # 缓存中应不存在该 ticker 的记录
            from trade_krono_cli.cache.kline import KlineCache

            kline = KlineCache(cache)
            assert kline.get_cached_date_range("sh.600519") is None
            cache.close()
        finally:
            # 避免因前面 cache.close() 重复调用导致问题；Cache.close 已幂等
            pass

    def test_nonempty_dataframe_writes_normally(self) -> None:
        cache = Cache()
        try:
            _write_merged_cache(
                cache,
                "sh.600519",
                _nonempty_df(),
                "2026-08-01",
                "2026-08-02",
                "d",
                adjustflag="1",
            )
            from trade_krono_cli.cache.kline import KlineCache

            kline = KlineCache(cache)
            rng = kline.get_cached_date_range("sh.600519")
            assert rng == ("2026-08-01", "2026-08-02")
        finally:
            cache.close()
