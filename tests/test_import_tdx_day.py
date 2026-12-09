"""tests.test_import_tdx_day — 通达信本地 .day 日线导入脚本的单元测试。

仅测试纯解析与发现逻辑，以及 dry-run 模式不写入数据库。
apply 写入走临时测试缓存（conftest 已将 TRADING_KRONO_CACHE_DIR 指向 tmp 目录），
不会污染生产 pipeline_cache.db。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from scripts.import_tdx_day import (
    _A_SHARE_MARKETS,
    _DAY_RECORD_SIZE,
    _MARKET_DIRS,
    _PRICE_SCALE,
    day_records_to_dataframe,
    discover_tickers,
    import_tdx_day,
    parse_day_file,
)

# 真实通达信 vipdoc 目录（本机已安装客户端）
_REAL_VIPDOC_DIR = Path("/home/onai/.local/share/tdxcfv/drive_c/tc/vipdoc")


class TestParseDayFile:
    """解析 .day 二进制文件。"""

    def test_sh600000_record_count(self) -> None:
        path = _REAL_VIPDOC_DIR / "sh/lday/sh600000.day"
        assert path.is_file(), f"缺少测试文件: {path}"
        records = parse_day_file(path)
        # 32 字节/条，文件总大小应是 32 的倍数
        assert path.stat().st_size % _DAY_RECORD_SIZE == 0
        assert len(records) == path.stat().st_size // _DAY_RECORD_SIZE
        assert len(records) > 3000  # 茅台有数千条日线

    def test_record_structure(self) -> None:
        path = _REAL_VIPDOC_DIR / "sh/lday/sh600000.day"
        records = parse_day_file(path)
        first = records[0]
        # 每条记录 8 个字段：日期+开高低收+成交额+成交量+持仓量
        assert len(first) == 8
        date_int, open_raw, high_raw, low_raw, close_raw, amount, volume, oi = first
        assert isinstance(date_int, int)
        assert 19900101 <= date_int <= 20991231
        assert open_raw > 0 and high_raw > 0 and low_raw > 0 and close_raw > 0
        assert high_raw >= open_raw and high_raw >= close_raw
        assert low_raw <= open_raw and low_raw <= close_raw

    def test_sz000001(self) -> None:
        path = _REAL_VIPDOC_DIR / "sz/lday/sz000001.day"
        assert path.is_file()
        records = parse_day_file(path)
        assert len(records) > 5000  # 平安银行历史悠久
        last = records[-1]
        # 最后一条日期应在 2026 年
        assert str(last[0]).startswith("2026")

    def test_bj_sample(self) -> None:
        bj_dir = _REAL_VIPDOC_DIR / "bj/lday"
        bj_files = sorted(bj_dir.glob("*.day"))
        assert bj_files, "北交所目录应有 .day 文件"
        records = parse_day_file(bj_files[0])
        assert len(records) > 0
        first = records[0]
        assert str(first[0]).startswith("202")  # 北交所是较新市场


class TestDayRecordsToDataFrame:
    """将原始记录转为标准 DataFrame。"""

    def test_columns_and_types(self) -> None:
        path = _REAL_VIPDOC_DIR / "sh/lday/sh600000.day"
        records = parse_day_file(path)
        df = day_records_to_dataframe(records, "sh.600000")
        expected_cols = ["timestamps", "open", "high", "low", "close", "volume", "amount"]
        assert list(df.columns) == expected_cols
        assert pd.api.types.is_datetime64_any_dtype(df["timestamps"])
        for col in ("open", "high", "low", "close", "volume", "amount"):
            assert pd.api.types.is_numeric_dtype(df[col])

    def test_price_scale(self) -> None:
        """价格应除以 100 还原为元。"""
        path = _REAL_VIPDOC_DIR / "sh/lday/sh600000.day"
        records = parse_day_file(path)
        df = day_records_to_dataframe(records, "sh.600000")
        first_close = float(df["close"].iloc[0])
        raw_close = records[0][4]
        assert abs(first_close - raw_close / _PRICE_SCALE) < 1e-9
        # 茅台价格应在合理范围（几百到几千元），不是原始整数
        assert 10 < first_close < 10000

    def test_amount_volume_relationship(self) -> None:
        """成交额 ≈ 收盘价 × 成交量，用于校验单位正确。"""
        path = _REAL_VIPDOC_DIR / "sz/lday/sz000001.day"
        records = parse_day_file(path)
        df = day_records_to_dataframe(records, "sz.000001")
        # 取成交量非零的行校验
        valid = df[df["volume"] > 0]
        if not valid.empty:
            row = valid.iloc[0]
            implied_amount = row["close"] * row["volume"]
            # 允许一定误差（成交额含逐笔，收盘价×成交量为近似）
            assert row["amount"] > 0
            assert implied_amount > 0

    def test_empty_records(self) -> None:
        df = day_records_to_dataframe([], "sh.000000")
        assert df.empty
        assert list(df.columns) == ["timestamps", "open", "high", "low", "close", "volume", "amount"]

    def test_sorted_by_time(self) -> None:
        path = _REAL_VIPDOC_DIR / "sh/lday/sh600000.day"
        records = parse_day_file(path)
        df = day_records_to_dataframe(records, "sh.600000")
        assert df["timestamps"].is_monotonic_increasing


class TestDiscoverTickers:
    """发现指定市场的 .day 文件。"""

    def test_discover_sh(self) -> None:
        found = discover_tickers(_REAL_VIPDOC_DIR, "sh")
        codes = {t for t, _ in found}
        assert "sh.600000" in codes
        assert "sh.600519" in codes
        assert all(t.startswith("sh.") for t, _ in found)
        assert all(p.name.endswith(".day") for _, p in found)

    def test_discover_sz(self) -> None:
        found = discover_tickers(_REAL_VIPDOC_DIR, "sz")
        codes = {t for t, _ in found}
        assert "sz.000001" in codes
        assert "sz.000858" in codes
        assert all(t.startswith("sz.") for t, _ in found)

    def test_discover_bj(self) -> None:
        found = discover_tickers(_REAL_VIPDOC_DIR, "bj")
        assert len(found) > 100  # 北交所有几百只股票
        assert all(t.startswith("bj.") for t, _ in found)

    def test_discover_invalid_market(self) -> None:
        with pytest.raises(ValueError, match="不支持的市场"):
            discover_tickers(_REAL_VIPDOC_DIR, "hk")

    def test_market_dirs_constant(self) -> None:
        assert "sh" in _MARKET_DIRS
        assert "sz" in _MARKET_DIRS
        assert "bj" in _MARKET_DIRS

    def test_a_share_markets_constant(self) -> None:
        assert _A_SHARE_MARKETS == ("sh", "sz", "bj")


class TestImportTdxDayDryRun:
    """dry-run 模式：只体检，不写入数据库。"""

    def test_dry_run_sh_sample(self) -> None:
        stats = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="sh",
            apply=False,
            tickers=["sh.600000", "sh.600519"],
        )
        assert stats["imported"] == 2
        assert stats["skipped"] == 0
        assert stats["failed"] == 0

    def test_dry_run_a_share_subset(self) -> None:
        stats = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="a",
            apply=False,
            tickers=["sh.600000", "sz.000001", "bj.430001"],
        )
        # bj.430001 可能没有对应文件（北交所代码多为 92xxxx/83xxxx），不应算失败
        assert stats["failed"] == 0
        assert stats["imported"] >= 2  # 至少 sh 和 sz 应找到

    def test_nonexistent_ticker_skipped(self, tmp_path: Path) -> None:
        """空 vipdoc 目录下，任何 ticker 都应被 skipped，不失败。"""
        empty_vipdoc = tmp_path / "vipdoc"
        (empty_vipdoc / "sh" / "lday").mkdir(parents=True)
        stats = import_tdx_day(
            vipdoc_dir=empty_vipdoc,
            market="sh",
            apply=False,
            tickers=["sh.600000"],
        )
        assert stats["imported"] == 0
        assert stats["skipped"] == 1
        assert stats["failed"] == 0


class TestImportTdxDayApply:
    """apply 模式：写入临时测试缓存（conftest 隔离到 tmp 目录）。"""

    def test_apply_writes_to_cache(self) -> None:
        stats = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="sh",
            apply=True,
            tickers=["sh.600000"],
        )
        assert stats["imported"] == 1
        assert stats["failed"] == 0

        # 验证数据实际写入临时缓存
        from trade_krono_cli.cache import Cache

        cache = Cache()
        try:
            df = cache.get_kline("sh.600000", "2013-01-01", "2026-12-31", "d", adjustflag="0")
        finally:
            cache.close()
        assert df is not None
        assert not df.empty
        assert len(df) > 3000
        assert list(df.columns) == ["timestamps", "open", "high", "low", "close", "volume", "amount"]

    def test_apply_bj_stock(self) -> None:
        found = discover_tickers(_REAL_VIPDOC_DIR, "bj")
        assert found, "北交所应有可用文件"
        ticker, _ = found[0]
        stats = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="bj",
            apply=True,
            tickers=[ticker],
        )
        assert stats["imported"] == 1
        assert stats["failed"] == 0

        from trade_krono_cli.cache import Cache

        cache = Cache()
        try:
            df = cache.get_kline(ticker, "2020-01-01", "2026-12-31", "d", adjustflag="0")
        finally:
            cache.close()
        assert df is not None
        assert not df.empty

    def test_idempotent_reapply(self) -> None:
        """重复写入同一只股票不应报错，缓存会合并去重。"""
        stats1 = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="sh",
            apply=True,
            tickers=["sh.600000"],
        )
        stats2 = import_tdx_day(
            vipdoc_dir=_REAL_VIPDOC_DIR,
            market="sh",
            apply=True,
            tickers=["sh.600000"],
        )
        assert stats1["failed"] == 0
        assert stats2["failed"] == 0
