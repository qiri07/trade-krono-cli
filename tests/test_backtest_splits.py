"""测试 trade_krono_cli.backtest_splits — 股票拆分检测与调整。

覆盖：
- detect_splits：正向拆分、反向拆分、阈值边界、检测禁用、缺失/非法前收盘、空输入
- apply_split_adjustment：无调整（因子 1.0）、有调整
- detect_split_for_ticker：正向/反向拆分事件、检测禁用、历史不足、非法价格
"""

from __future__ import annotations

import pytest

from trade_krono_cli.backtest_splits import (
    apply_split_adjustment,
    detect_split_for_ticker,
    detect_splits,
)

# ── detect_splits ──────────────────────────────────────────────────────


class TestDetectSplits:
    def test_forward_split_detected(self) -> None:
        """价格跌破 1/threshold（如跌至 30% 以下）→ 调整因子 = ratio"""
        prices = {"A": 3.0, "B": 2.0}
        prev_close = {"A": 10.0, "B": 10.0}
        result = detect_splits(prices, prev_close, split_ratio_threshold=3.0)
        assert result == {"A": 0.3, "B": 0.2}

    def test_reverse_split_detected(self) -> None:
        """价格涨超 threshold（如合并股份）→ 调整因子 = 1/ratio"""
        prices = {"A": 30.0}
        prev_close = {"A": 10.0}
        result = detect_splits(prices, prev_close, split_ratio_threshold=3.0)
        assert result == {"A": pytest.approx(1.0 / 3.0)}

    def test_no_split_returns_empty(self) -> None:
        """正常价格变化未超过阈值 → 空字典"""
        prices = {"A": 10.5}
        prev_close = {"A": 10.0}
        assert detect_splits(prices, prev_close) == {}

    def test_detection_disabled_returns_empty(self) -> None:
        prices = {"A": 5.0}
        prev_close = {"A": 10.0}
        assert detect_splits(prices, prev_close, enable_split_detection=False) == {}

    def test_missing_prev_close_skipped(self) -> None:
        prices = {"A": 5.0, "B": 10.0}
        prev_close = {"A": 10.0}  # B 缺失
        assert detect_splits(prices, prev_close) == {}

    def test_non_positive_price_skipped(self) -> None:
        prices = {"A": 0.0, "B": -5.0, "C": 10.0}
        prev_close = {"A": 10.0, "B": 10.0, "C": 20.0}
        assert detect_splits(prices, prev_close) == {}

    def test_empty_input(self) -> None:
        assert detect_splits({}, {}) == {}


# ── apply_split_adjustment ─────────────────────────────────────────────


class TestApplySplitAdjustment:
    def test_no_adjustment_returns_price(self) -> None:
        assert apply_split_adjustment(100.0, 1.0) == 100.0

    def test_applies_factor(self) -> None:
        assert apply_split_adjustment(100.0, 0.5) == 50.0
        assert apply_split_adjustment(100.0, 2.0) == 200.0


# ── detect_split_for_ticker ────────────────────────────────────────────


class TestDetectSplitForTicker:
    def test_forward_split_event(self) -> None:
        history = [("2026-01-01", 20.0), ("2026-01-02", 6.0)]
        events = detect_split_for_ticker("A", history, split_ratio_threshold=3.0)
        assert len(events) == 1
        assert events[0] == {
            "date": "2026-01-02",
            "ticker": "A",
            "ratio": 0.3,
            "type": "forward_split",
            "adjustment_factor": 0.3,
        }

    def test_reverse_split_event(self) -> None:
        history = [("2026-01-01", 10.0), ("2026-01-02", 30.0)]
        events = detect_split_for_ticker("A", history, split_ratio_threshold=3.0)
        assert len(events) == 1
        assert events[0]["type"] == "reverse_split"
        assert events[0]["ratio"] == pytest.approx(3.0)
        # 代码会将 adjustment_factor 四舍五入保留 4 位小数
        assert events[0]["adjustment_factor"] == pytest.approx(0.3333)

    def test_no_event(self) -> None:
        history = [("2026-01-01", 10.0), ("2026-01-02", 10.5)]
        assert detect_split_for_ticker("A", history) == []

    def test_detection_disabled(self) -> None:
        history = [("2026-01-01", 20.0), ("2026-01-02", 10.0)]
        assert detect_split_for_ticker("A", history, enable_split_detection=False) == []

    def test_insufficient_history(self) -> None:
        assert detect_split_for_ticker("A", [("2026-01-01", 10.0)]) == []

    def test_non_positive_price_skipped(self) -> None:
        history = [("2026-01-01", 0.0), ("2026-01-02", 10.0)]
        assert detect_split_for_ticker("A", history) == []
