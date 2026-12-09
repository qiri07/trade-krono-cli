"""tests.test_convert_tdx_to_qfq — 调权转写脚本单元测试。

所有测试使用独立的 tmp 缓存（tmp_path），数据源通过 mock 提供，不触发真实网络请求。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import pytest

if TYPE_CHECKING:
    from pathlib import Path

from scripts.convert_tdx_to_qfq import convert_tdx_to_qfq
from trade_krono_cli.cache import Cache
from trade_krono_cli.data_providers.base import KlineData


def _make_qfq_df(n: int = 5) -> pd.DataFrame:
    """生成测试用的前复权 DataFrame。"""
    dates = pd.date_range("2026-01-01", periods=n, freq="D")
    return pd.DataFrame({
        "timestamps": dates,
        "open": [100.0 + i for i in range(n)],
        "high": [103.0 + i for i in range(n)],
        "low": [99.0 + i for i in range(n)],
        "close": [101.0 + i for i in range(n)],
        "volume": [1e6] * n,
        "amount": [1e8] * n,
    })


def _make_kline_data(df: pd.DataFrame) -> KlineData:
    """将 DataFrame 包装为 KlineData。"""
    return KlineData(
        timestamps=df["timestamps"].tolist(),
        open=df["open"].tolist(),
        high=df["high"].tolist(),
        low=df["low"].tolist(),
        close=df["close"].tolist(),
        volume=df["volume"].tolist(),
        amount=df["amount"].tolist(),
    )


class _MockProvider:
    """模拟数据源，返回固定的前复权 K 线数据。"""

    supports_kline = True

    def __init__(self, df: pd.DataFrame | None = None, fail: bool = False):
        self._df = df
        self._fail = fail

    def fetch_kline(self, ticker, start_date, end_date, frequency="d", adjustflag="1"):  # noqa: ARG002
        if self._fail:
            raise RuntimeError("mock provider failure")
        if self._df is None:
            return None
        return _make_kline_data(self._df)


class _MockFactory:
    """模拟工厂，根据配置返回 mock provider。"""

    def __init__(self, df: pd.DataFrame | None = None, fail: bool = False):
        self._df = df
        self._fail = fail

    def get_provider(self, name: str):  # noqa: ARG002
        if self._fail:
            return None
        return _MockProvider(self._df, fail=self._fail)


def _write_raw(cache: Cache, ticker: str, start: str, end: str, n: int = 10):
    """写入一段 adjustflag='0' 的原始 K 线到缓存。"""
    dates = pd.date_range(start, periods=n, freq="D")
    df = pd.DataFrame({
        "timestamps": dates,
        "open": [100.0 + i for i in range(n)],
        "high": [103.0 + i for i in range(n)],
        "low": [99.0 + i for i in range(n)],
        "close": [101.0 + i for i in range(n)],
        "volume": [1e6] * n,
        "amount": [1e8] * n,
    })
    cache.set_kline(ticker, start, end, "d", df, ttl=0.0, adjustflag="0")


def _make_cache(tmp_path: Path) -> Cache:
    """创建独立的测试 Cache 实例。"""
    return Cache(db_path=tmp_path / "test_cache.db")


class TestConvertBasic:
    """基本转写流程测试。"""

    def test_convert_writes_qfq(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            qfq_df = _make_qfq_df(5)
            factory = _MockFactory(df=qfq_df)
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True)  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0

            # 验证 '1' 数据已写入
            df = cache.get_kline("sh.600000", "2026-01-01", "2026-01-10", "d", adjustflag="1")
            assert df is not None
            assert not df.empty
            assert len(df) == 5
        finally:
            cache.close()

    def test_dry_run_no_write(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=False)  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0

            # dry-run 不应写入 '1' 数据
            df = cache.get_kline("sh.600000", "2026-01-01", "2026-01-10", "d", adjustflag="1")
            assert df is None or df.empty
        finally:
            cache.close()

    def test_skip_existing_qfq(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            # 预先写入 '1' 数据
            cache.set_kline("sh.600000", "2026-01-01", "2026-01-10", "d", _make_qfq_df(5), ttl=0.0, adjustflag="1")
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, mode="skip")  # type: ignore[arg-type]
            assert stats["skipped"] == 1
            assert stats["imported"] == 0
            assert stats["failed"] == 0
        finally:
            cache.close()

    def test_overwrite_existing_qfq(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            # 预先写入旧 '1' 数据（close=999 标记）
            old_df = _make_qfq_df(5)
            old_df["close"] = [999.0] * 5
            cache.set_kline("sh.600000", "2026-01-01", "2026-01-10", "d", old_df, ttl=0.0, adjustflag="1")
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, mode="overwrite")  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0

            # 验证 '1' 数据已被新数据覆盖（close 不再是 999）
            df = cache.get_kline("sh.600000", "2026-01-01", "2026-01-10", "d", adjustflag="1")
            assert df is not None
            assert not df.empty
            assert (df["close"] != 999.0).all()
        finally:
            cache.close()

    def test_no_raw_data_skipped(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, tickers=["sh.000000"])  # type: ignore[arg-type]
            assert stats["skipped"] == 1
            assert stats["imported"] == 0
            assert stats["failed"] == 0
        finally:
            cache.close()

    def test_ticker_filter(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            _write_raw(cache, "sz.000001", "2026-01-01", "2026-01-10", n=5)
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, tickers=["sh.600000"])  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0
        finally:
            cache.close()

    def test_provider_all_fail(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            factory = _MockFactory(df=None, fail=True)
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True)  # type: ignore[arg-type]
            assert stats["failed"] == 1
            assert stats["imported"] == 0
            assert stats["skipped"] == 0
        finally:
            cache.close()

    def test_invalid_mode_raises(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            with pytest.raises(ValueError, match="不支持的 mode"):
                convert_tdx_to_qfq(cache=cache, factory=_MockFactory(), apply=True, mode="invalid")  # type: ignore[arg-type]
        finally:
            cache.close()


class TestMarketFilter:
    """按市场过滤测试。"""

    def test_market_sh_only(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            _write_raw(cache, "sz.000001", "2026-01-01", "2026-01-10", n=5)
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, market="sh")  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0
        finally:
            cache.close()

    def test_market_sz_only(self, tmp_path: Path):
        cache = _make_cache(tmp_path)
        try:
            _write_raw(cache, "sh.600000", "2026-01-01", "2026-01-10", n=5)
            _write_raw(cache, "sz.000001", "2026-01-01", "2026-01-10", n=5)
            factory = _MockFactory(df=_make_qfq_df(5))
            stats = convert_tdx_to_qfq(cache=cache, factory=factory, apply=True, market="sz")  # type: ignore[arg-type]
            assert stats["imported"] == 1
            assert stats["skipped"] == 0
            assert stats["failed"] == 0
        finally:
            cache.close()
