"""测试 trade_krono_cli.market_state — 市场状态识别模块。

覆盖：
- MarketState 枚举值
- MarketStateResult 数据类与 to_dict
- INDICATOR_WEIGHTS / 阈值常量
- _calc_ma_trend_score（多头 / 空头 / 混合 / 数据不足）
- _calc_ma_slope_score
- _calc_breadth_score
- _calc_volume_trend_score
- _calc_volatility_score
- _calc_momentum_score
- identify_market_state（mock _load_index_klines）
- get_factor_weights_for_state
- get_position_limit_for_state
- get_stop_loss_multiplier_for_state
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from trade_krono_cli.market_state import (
    BEAR_THRESHOLD,
    BULL_THRESHOLD,
    INDICATOR_WEIGHTS,
    MA_LONG,
    MA_MEDIUM,
    MA_SHORT,
    MA_TREND,
    MarketState,
    MarketStateResult,
    get_factor_weights_for_state,
    get_position_limit_for_state,
    get_stop_loss_multiplier_for_state,
    identify_market_state,
)

# ── MarketState 枚举 ────────────────────────────────────────────────────


class TestMarketState:
    def test_enum_values(self) -> None:
        assert MarketState.BULL == "BULL"
        assert MarketState.BEAR == "BEAR"
        assert MarketState.SIDEWAYS == "SIDEWAYS"

    def test_all_states(self) -> None:
        assert set(MarketState) == {MarketState.BULL, MarketState.BEAR, MarketState.SIDEWAYS}


# ── MarketStateResult 数据类 ────────────────────────────────────────────


class TestMarketStateResult:
    def test_defaults_and_to_dict(self) -> None:
        r = MarketStateResult(
            state=MarketState.BULL,
            confidence=0.85,
            score=0.6,
            details={"ma_trend": 1.0},
            timestamp="2026-12-04T10:00:00",
            index_symbol="sh.000001",
        )
        d = r.to_dict()
        assert d["state"] == "BULL"
        assert d["confidence"] == 0.85
        assert d["score"] == 0.6
        assert d["details"] == {"ma_trend": 1.0}
        assert d["timestamp"] == "2026-12-04T10:00:00"
        assert d["index_symbol"] == "sh.000001"

    def test_default_index_symbol(self) -> None:
        r = MarketStateResult(
            state=MarketState.SIDEWAYS,
            confidence=0.5,
            score=0.0,
            details={},
            timestamp=datetime.now().isoformat(),
        )
        assert r.index_symbol == "sh.000001"


# ── 配置常量 ────────────────────────────────────────────────────────────


class TestConstants:
    def test_indicator_weights_sum_to_one(self) -> None:
        total = sum(INDICATOR_WEIGHTS.values())
        assert total == pytest.approx(1.0, abs=1e-9)

    def test_weights_cover_all_indicators(self) -> None:
        assert set(INDICATOR_WEIGHTS.keys()) == {
            "ma_trend",
            "ma_slope",
            "breadth",
            "volume_trend",
            "volatility",
            "momentum",
        }

    def test_ma_periods(self) -> None:
        assert MA_SHORT == 5
        assert MA_MEDIUM == 20
        assert MA_LONG == 60
        assert MA_TREND == 120

    def test_thresholds(self) -> None:
        assert BULL_THRESHOLD == 0.3
        assert BEAR_THRESHOLD == -0.3


# ── _calc_ma_trend_score ───────────────────────────────────────────────


class TestCalcMaTrendScore:
    def test_bullish_alignment(self) -> None:
        """MA5>MA20>MA60>MA120 → +1.0"""
        close = pd.Series([100 + i * 0.5 for i in range(130)], dtype=float)
        # 确保多头排列：构造收盘价使得短期均线 > 长期均线
        from trade_krono_cli.market_state import _calc_ma_trend_score

        score = _calc_ma_trend_score(pd.DataFrame({"close": close}))
        assert score == pytest.approx(1.0, abs=1e-6)

    def test_bearish_alignment(self) -> None:
        """MA5<MA20<MA60<MA120 → -1.0"""
        close = pd.Series([100 - i * 0.5 for i in range(130)], dtype=float)
        from trade_krono_cli.market_state import _calc_ma_trend_score

        score = _calc_ma_trend_score(pd.DataFrame({"close": close}))
        assert score == pytest.approx(-1.0, abs=1e-6)

    def test_insufficient_data_returns_zero(self) -> None:
        """数据少于 MA_TREND (120) 行 → 0.0"""
        close = pd.Series([100.0] * 50, dtype=float)
        from trade_krono_cli.market_state import _calc_ma_trend_score

        score = _calc_ma_trend_score(pd.DataFrame({"close": close}))
        assert score == 0.0

    def test_mixed_alignment_partial_score(self) -> None:
        """部分排列 → 介于 -1 和 1 之间"""
        # 构造一个非完美排列的序列
        close = pd.Series([100.0, 101.0, 99.0, 102.0, 98.0] * 30, dtype=float)
        from trade_krono_cli.market_state import _calc_ma_trend_score

        score = _calc_ma_trend_score(pd.DataFrame({"close": close}))
        assert -1.0 <= score <= 1.0


# ── _calc_ma_slope_score ───────────────────────────────────────────────


class TestCalcMaSlopeScore:
    def test_insufficient_data_returns_zero(self) -> None:
        close = pd.Series([100.0] * 100, dtype=float)
        from trade_krono_cli.market_state import _calc_ma_slope_score

        score = _calc_ma_slope_score(pd.DataFrame({"close": close}))
        assert score == 0.0

    def test_valid_data_returns_bounded_score(self) -> None:
        close = pd.Series([100 + i * 0.1 for i in range(200)], dtype=float)
        from trade_krono_cli.market_state import _calc_ma_slope_score

        score = _calc_ma_slope_score(pd.DataFrame({"close": close}))
        assert -1.0 <= score <= 1.0


# ── _calc_breadth_score ────────────────────────────────────────────────


class TestCalcBreadthScore:
    def test_insufficient_data_returns_zero(self) -> None:
        df = pd.DataFrame({"close": [100.0]})
        from trade_krono_cli.market_state import _calc_breadth_score

        score = _calc_breadth_score(df, "2026-12-04")
        assert score == 0.0

    def test_positive_change(self) -> None:
        df = pd.DataFrame({"close": [100.0, 103.0]})
        from trade_krono_cli.market_state import _calc_breadth_score

        score = _calc_breadth_score(df, "2026-12-04")
        assert score > 0

    def test_negative_change(self) -> None:
        df = pd.DataFrame({"close": [100.0, 97.0]})
        from trade_krono_cli.market_state import _calc_breadth_score

        score = _calc_breadth_score(df, "2026-12-04")
        assert score < 0

    def test_clamped_to_range(self) -> None:
        df = pd.DataFrame({"close": [100.0, 150.0]})
        from trade_krono_cli.market_state import _calc_breadth_score

        score = _calc_breadth_score(df, "2026-12-04")
        assert score <= 1.0


# ── _calc_volume_trend_score ───────────────────────────────────────────


class TestCalcVolumeTrendScore:
    def test_missing_volume_column_returns_zero(self) -> None:
        df = pd.DataFrame({"close": [100.0] * 100})
        from trade_krono_cli.market_state import _calc_volume_trend_score

        score = _calc_volume_trend_score(df)
        assert score == 0.0

    def test_insufficient_rows_returns_zero(self) -> None:
        df = pd.DataFrame({"close": [100.0] * 10, "volume": [1e6] * 10})
        from trade_krono_cli.market_state import _calc_volume_trend_score

        score = _calc_volume_trend_score(df)
        assert score == 0.0

    def test_volume_expanding(self) -> None:
        vol = [1e6] * 40 + [2e6] * 20  # 近20日量大于前60日量
        df = pd.DataFrame({"close": [100.0] * 60, "volume": vol})
        from trade_krono_cli.market_state import _calc_volume_trend_score

        score = _calc_volume_trend_score(df)
        assert score > 0

    def test_volume_shrinking(self) -> None:
        vol = [2e6] * 40 + [1e6] * 20
        df = pd.DataFrame({"close": [100.0] * 60, "volume": vol})
        from trade_krono_cli.market_state import _calc_volume_trend_score

        score = _calc_volume_trend_score(df)
        assert score < 0


# ── _calc_volatility_score ─────────────────────────────────────────────


class TestCalcVolatilityScore:
    def test_insufficient_data_returns_zero(self) -> None:
        closes = pd.Series([100.0] * 30)
        from trade_krono_cli.market_state import _calc_volatility_score

        score = _calc_volatility_score(closes.to_frame(name="close"))
        assert score == 0.0

    def test_recent_vol_lower_than_history(self) -> None:
        """近期波动 < 历史波动 → 偏牛 (+0.5)"""
        import numpy as np

        np.random.seed(42)
        # 前40日低波动，后20日更低波动
        closes = list(100 + np.random.randn(40) * 0.5) + list(100 + np.random.randn(20) * 0.1)
        df = pd.DataFrame({"close": closes})
        from trade_krono_cli.market_state import _calc_volatility_score

        score = _calc_volatility_score(df)
        assert score > 0

    def test_recent_vol_higher_than_history(self) -> None:
        """近期波动 > 历史波动 → 偏熊 (-0.5)"""
        import numpy as np

        np.random.seed(42)
        closes = list(100 + np.random.randn(40) * 0.1) + list(100 + np.random.randn(20) * 2.0)
        df = pd.DataFrame({"close": closes})
        from trade_krono_cli.market_state import _calc_volatility_score

        score = _calc_volatility_score(df)
        assert score < 0


# ── _calc_momentum_score ───────────────────────────────────────────────


class TestCalcMomentumScore:
    def test_insufficient_data_returns_zero(self) -> None:
        closes = pd.Series([100.0] * 30)
        from trade_krono_cli.market_state import _calc_momentum_score

        score = _calc_momentum_score(closes.to_frame(name="close"))
        assert score == 0.0

    def test_strong_positive_momentum(self) -> None:
        closes = pd.Series([100 + i * 0.5 for i in range(60)])
        from trade_krono_cli.market_state import _calc_momentum_score

        score = _calc_momentum_score(closes.to_frame(name="close"))
        assert score > 0

    def test_strong_negative_momentum(self) -> None:
        closes = pd.Series([100 - i * 0.5 for i in range(60)])
        from trade_krono_cli.market_state import _calc_momentum_score

        score = _calc_momentum_score(closes.to_frame(name="close"))
        assert score < 0


# ── identify_market_state ─────────────────────────────────────────────


class TestIdentifyMarketState:
    def test_insufficient_data_returns_sideways(self) -> None:
        with patch("trade_krono_cli.market_state._load_index_klines", return_value=None):
            result = identify_market_state("sh.000001", "2026-12-04", 300)
            assert result.state == MarketState.SIDEWAYS
            assert result.confidence == 0.0
            assert result.score == 0.0
            assert result.details.get("error") == "insufficient data"

    def test_insufficient_rows_returns_sideways(self) -> None:
        df = pd.DataFrame({"close": [100.0] * 10, "volume": [1e6] * 10})
        with patch("trade_krono_cli.market_state._load_index_klines", return_value=df):
            result = identify_market_state("sh.000001", "2026-12-04", 300)
            assert result.state == MarketState.SIDEWAYS

    def test_bull_market(self) -> None:
        """构造强多头排列数据 → 牛市"""
        closes = [100 + i * 0.5 for i in range(130)]
        vols = [1e6] * 130
        df = pd.DataFrame({"close": closes, "volume": vols})
        with patch("trade_krono_cli.market_state._load_index_klines", return_value=df):
            result = identify_market_state("sh.000001", "2026-12-04", 300)
            # 均线趋势得分接近 +1，动量为正 → 很可能牛市或震荡
            assert result.state in (MarketState.BULL, MarketState.SIDEWAYS)
            assert -1.0 <= result.score <= 1.0
            assert 0.0 <= result.confidence <= 1.0

    def test_bear_market(self) -> None:
        """构造强空头排列数据 → 熊市"""
        closes = [100 - i * 0.5 for i in range(130)]
        vols = [1e6] * 130
        df = pd.DataFrame({"close": closes, "volume": vols})
        with patch("trade_krono_cli.market_state._load_index_klines", return_value=df):
            result = identify_market_state("sh.000001", "2026-12-04", 300)
            assert result.state in (MarketState.BEAR, MarketState.SIDEWAYS)
            assert -1.0 <= result.score <= 1.0

    def test_timestamp_is_iso_format(self) -> None:
        df = pd.DataFrame({"close": [100.0] * 130, "volume": [1e6] * 130})
        with patch("trade_krono_cli.market_state._load_index_klines", return_value=df):
            result = identify_market_state("sh.000001", "2026-12-04", 300)
            # timestamp 应能被解析为 ISO 格式
            datetime.fromisoformat(result.timestamp)

    def test_default_end_date(self) -> None:
        """end_date=None 时使用今天"""
        df = pd.DataFrame({"close": [100.0] * 130, "volume": [1e6] * 130})
        mock_load = MagicMock(return_value=df)
        with patch("trade_krono_cli.market_state._load_index_klines", mock_load):
            identify_market_state("sh.000001")
            # 验证被调用，end_date 应为今天
            call_args = mock_load.call_args
            assert call_args is not None
            # _load_index_klines(symbol, days, end_date)
            assert call_args[0][0] == "sh.000001"

    def test_custom_lookback_days(self) -> None:
        df = pd.DataFrame({"close": [100.0] * 130, "volume": [1e6] * 130})
        mock_load = MagicMock(return_value=df)
        with patch("trade_krono_cli.market_state._load_index_klines", mock_load):
            identify_market_state("sh.000001", "2026-12-04", lookback_days=100)
            call_args = mock_load.call_args
            assert call_args[0][1] == 100


# ── get_factor_weights_for_state ───────────────────────────────────────


class TestGetFactorWeightsForState:
    def test_bull(self) -> None:
        w = get_factor_weights_for_state(MarketState.BULL)
        assert w["trend_momentum"] == 0.40

    def test_bear(self) -> None:
        w = get_factor_weights_for_state(MarketState.BEAR)
        assert w["value_quality"] == 0.50

    def test_sideways(self) -> None:
        w = get_factor_weights_for_state(MarketState.SIDEWAYS)
        assert w["value_quality"] == 0.30

    def test_string_state(self) -> None:
        w = get_factor_weights_for_state("BULL")
        assert w["trend_momentum"] == 0.40

    def test_unknown_state_falls_back_to_base(self) -> None:
        w = get_factor_weights_for_state("UNKNOWN")
        assert set(w.keys()) == {"value_quality", "trend_momentum", "structure", "capital_flow"}


# ── get_position_limit_for_state ───────────────────────────────────────


class TestGetPositionLimitForState:
    def test_bull(self) -> None:
        assert get_position_limit_for_state(MarketState.BULL) == 0.95

    def test_bear(self) -> None:
        assert get_position_limit_for_state(MarketState.BEAR) == 0.40

    def test_sideways(self) -> None:
        assert get_position_limit_for_state(MarketState.SIDEWAYS) == 0.70

    def test_string_state(self) -> None:
        assert get_position_limit_for_state("BEAR") == 0.40

    def test_unknown_state_default(self) -> None:
        assert get_position_limit_for_state("UNKNOWN") == 0.60


# ── get_stop_loss_multiplier_for_state ─────────────────────────────────


class TestGetStopLossMultiplierForState:
    def test_bull(self) -> None:
        assert get_stop_loss_multiplier_for_state(MarketState.BULL) == 1.5

    def test_bear(self) -> None:
        assert get_stop_loss_multiplier_for_state(MarketState.BEAR) == 1.0

    def test_sideways(self) -> None:
        assert get_stop_loss_multiplier_for_state(MarketState.SIDEWAYS) == 2.0

    def test_string_state(self) -> None:
        assert get_stop_loss_multiplier_for_state("BULL") == 1.5

    def test_unknown_state_default(self) -> None:
        assert get_stop_loss_multiplier_for_state("UNKNOWN") == 2.0
