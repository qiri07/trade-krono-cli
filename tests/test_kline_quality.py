"""trade_krono_cli.kline_quality — K 线复权污染修复的单元测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from trade_krono_cli.kline_quality import audit_kline, repair_kline, repair_kline_df


def _frame(
    closes: list[float],
    *,
    volumes: list[float] | None = None,
) -> pd.DataFrame:
    """按收盘价序列构造等长 OHLCV 数据。"""
    n = len(closes)
    close = np.asarray(closes, dtype=float)
    volume = np.asarray(volumes, dtype=float) if volumes is not None else np.full(n, 1e6)
    return pd.DataFrame(
        {
            "timestamps": pd.date_range("2024-01-01", periods=n, freq="B"),
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": volume,
        }
    )


def _max_jump(df: pd.DataFrame) -> float:
    close = pd.to_numeric(df["close"], errors="coerce")
    ratio = (close / close.shift(1)).dropna()
    return float((ratio - 1.0).abs().max())


class TestNoopCases:
    def test_normal_series_unchanged(self) -> None:
        """正常单调序列不产生任何改动。"""
        df = _frame([10.0 + 0.01 * i for i in range(60)])
        repaired, report = repair_kline(df, "sh.600000")

        assert report.changed is False
        assert report.removed_flat_rows == 0
        assert report.basis_breaks == 0
        pd.testing.assert_frame_equal(repaired, df)

    def test_none_and_empty_passthrough(self) -> None:
        """空输入原样返回。"""
        assert repair_kline(None, "sh.600000")[0] is None
        empty = pd.DataFrame()
        repaired, report = repair_kline(empty, "sh.600000")
        assert repaired is empty
        assert report.changed is False


class TestFlatPlaceholders:
    def test_drop_flat_rows_at_wrong_scale(self) -> None:
        """停牌占位符（volume=0、O=H=L=C、价格放大）应被删除。"""
        closes = [30.0] * 40 + [104.406946] * 2 + [31.0] * 40
        volumes = [1e6] * 40 + [0.0] * 2 + [1e6] * 40
        df = _frame(closes, volumes=volumes)

        repaired, report = repair_kline(df, "sh.600323")
        assert repaired is not None
        assert report.removed_flat_rows == 2
        assert len(repaired) == 80
        assert report.rescaled_rows == 0
        assert _max_jump(repaired) < 0.5
        assert float(repaired["close"].max()) < 40.0

    def test_keep_rows_when_flat_dominates(self) -> None:
        """零成交平线行占多数（如港股坏数据）时不删除，避免清空序列。"""
        df = _frame([1.0] * 10, volumes=[0.0] * 10)
        repaired, report = repair_kline(df, "hk.04333")

        assert report.removed_flat_rows == 0
        assert report.skipped_reason
        assert repaired is not None
        assert len(repaired) == 10


class TestBasisRescale:
    def test_rescale_middle_segment_to_majority(self) -> None:
        """中间整段被放大 4 倍时，按主段（行数最多）重标定。"""
        closes = [10.0] * 100 + [40.0] * 10 + [10.5] * 100
        df = _frame(closes)

        repaired, report = repair_kline(df, "sh.600233")
        assert repaired is not None
        assert report.basis_breaks == 2
        assert report.rescaled_rows > 0
        assert _max_jump(repaired) < 0.5
        # 全序列统一到主段口径后，价格应落在 10~11 区间
        assert float(repaired["close"].min()) > 9.5
        assert float(repaired["close"].max()) < 11.5

    def test_rescale_tail_segment_to_majority(self) -> None:
        """尾部整段被放大时也要归一到历史主段（不能以最后一段为基准）。"""
        closes = [9.0] * 200 + [39.9] * 5
        df = _frame(closes)

        repaired, report = repair_kline(df, "sh.600186")
        assert repaired is not None
        assert report.basis_breaks == 1
        assert _max_jump(repaired) < 0.5
        assert float(repaired["close"].iloc[-1]) == pytest.approx(9.0, rel=0.05)
        assert report.rescaled_rows == 5

    def test_rescale_preserves_volume(self) -> None:
        """复权重标定只改价格，不改成交量。"""
        closes = [10.0] * 100 + [40.0] * 10 + [10.5] * 100
        volumes = [float(1000 + i) for i in range(len(closes))]
        df = _frame(closes, volumes=volumes)

        repaired, _ = repair_kline(df, "sh.600233")
        assert repaired is not None
        np.testing.assert_allclose(repaired["volume"].to_numpy(), volumes)

    def test_idempotent(self) -> None:
        """修复两次结果一致。"""
        closes = [10.0] * 100 + [40.0] * 10 + [10.5] * 100
        first, _ = repair_kline(_frame(closes), "sh.600233")
        assert first is not None
        second, report = repair_kline(first, "sh.600233")
        assert second is not None
        assert report.changed is False
        pd.testing.assert_frame_equal(first, second)


class TestSkipGuards:
    def test_non_positive_prices_skip_rescale(self) -> None:
        """减法复权导致非正价格时放弃重标定，避免放大成垃圾值。"""
        closes = [-0.5, -0.6, -0.8, 0.3, 0.5, 0.6] * 20
        df = _frame(closes)

        repaired, report = repair_kline(df, "sz.000937")
        assert repaired is not None
        assert report.rescaled_rows == 0
        assert "非正" in report.skipped_reason
        np.testing.assert_allclose(repaired["close"].to_numpy(), closes)

    def test_absurd_jump_skips_rescale(self) -> None:
        """单日跳变倍数离谱（如 1e6 倍）视为数据损坏，不做重标定。"""
        closes = [10.0] * 50 + [1e7] + [10.0] * 50
        df = _frame(closes)

        repaired, report = repair_kline(df, "sh.600000")
        assert repaired is not None
        assert report.rescaled_rows == 0
        assert "跳变倍数异常" in report.skipped_reason

    def test_missing_close_passthrough(self) -> None:
        """缺少收盘价列时只做占位符清理。"""
        df = pd.DataFrame(
            {
                "timestamps": pd.date_range("2024-01-01", periods=3, freq="B"),
                "volume": [0.0, 1.0, 2.0],
            }
        )
        repaired, report = repair_kline(df, "sh.600000")
        assert repaired is not None
        assert report.changed is False


class TestRepairKlineDf:
    def test_returns_frame_only(self) -> None:
        """便捷封装只返回 DataFrame。"""
        df = _frame([10.0] * 100 + [40.0] * 10)
        repaired = repair_kline_df(df, "sh.600233")
        assert isinstance(repaired, pd.DataFrame)
        assert _max_jump(repaired) < 0.5

    def test_none_passthrough(self) -> None:
        assert repair_kline_df(None) is None


class TestAuditKline:
    """体检判据：任一异常计数非零即应暴露，价格类异常标记 severe。"""

    def test_clean_series(self) -> None:
        audit = audit_kline(_frame([10.0 + 0.01 * i for i in range(60)]), "sh.600000")
        assert audit.has_issues is False
        assert audit.severe is False
        assert audit.rows == 60
        assert audit.start == "2024-01-01"
        assert audit.describe() == "正常"

    def test_detects_jump_and_non_positive(self) -> None:
        audit = audit_kline(_frame([10.0] * 50 + [40.0] + [-1.0] * 5), "sh.600000")
        assert audit.jump_count >= 1
        assert audit.max_jump_ratio > 1.5
        assert audit.non_positive_prices == 5
        assert audit.severe is True
        assert "非正价" in audit.describe()

    def test_detects_flat_placeholder_rows(self) -> None:
        closes = [10.0] * 40 + [30.0] * 2
        volumes = [1e6] * 40 + [0.0] * 2
        audit = audit_kline(_frame(closes, volumes=volumes), "sh.600323")
        assert audit.flat_placeholder_rows == 2
        assert audit.severe is True

    def test_detects_duplicate_timestamps(self) -> None:
        df = _frame([10.0] * 10)
        df = pd.concat([df, df.iloc[[-1]]], ignore_index=True)
        audit = audit_kline(df, "sh.600000")
        assert audit.duplicate_timestamps == 1
        assert audit.has_issues is True
        assert audit.severe is False

    def test_missing_columns_reported(self) -> None:
        audit = audit_kline(pd.DataFrame({"close": [1.0, 2.0]}), "sh.600000")
        assert "volume" in audit.missing_columns
        assert audit.severe is True
        assert "缺列" in audit.describe()

    def test_empty_returns_clean_report(self) -> None:
        audit = audit_kline(None, "sh.600000")
        assert audit.rows == 0
        assert audit.has_issues is False

    def test_repaired_series_passes_audit(self) -> None:
        """修复后的序列不应再被判为严重异常。"""
        closes = [10.0] * 100 + [40.0] * 10 + [10.5] * 100
        repaired, _ = repair_kline(_frame(closes), "sh.600233")
        assert repaired is not None
        audit = audit_kline(repaired, "sh.600233")
        assert audit.severe is False
