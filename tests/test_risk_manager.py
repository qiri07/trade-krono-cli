"""测试 trade_krono_cli.risk_manager — 风险管理模块。

覆盖：
- SignalType / RiskLevel 枚举值
- calculate_atr：数据不足、全平价、正常计算
- calculate_position_size：基础仓位、ATR/价格无效兜底、仓位上限双重约束、信号类型与市场状态影响
- calculate_stop_loss：初始止损、移动止损激活/未激活
- calculate_take_profit：主止盈价与分批止盈档位
- check_portfolio_risk：单只/行业集中度、现金比例、空仓、熊市预警升级
- assess_signal_risk：技术面/基本面评分、高风险信号、市场状态、各风险等级
"""

from __future__ import annotations

import pandas as pd
import pytest

from trade_krono_cli.market_state import MarketState
from trade_krono_cli.risk_manager import (
    DEFAULT_ATR_PERIOD,
    RiskLevel,
    SignalType,
    assess_signal_risk,
    calculate_atr,
    calculate_position_size,
    calculate_stop_loss,
    calculate_take_profit,
    check_portfolio_risk,
)


def _ohlcv_df(n: int = 30) -> pd.DataFrame:
    """构造带 high/low/close 的 K 线 DataFrame。"""
    return pd.DataFrame(
        {
            "high": [100.0 + i for i in range(n)],
            "low": [99.0 + i for i in range(n)],
            "close": [99.5 + i for i in range(n)],
        }
    )


# ── SignalType / RiskLevel ─────────────────────────────────────────────


class TestEnums:
    def test_signal_type_values(self) -> None:
        assert SignalType.TREND_FOLLOWING == "trend_following"
        assert SignalType.MEAN_REVERSION == "mean_reversion"
        assert SignalType.BREAKOUT == "breakout"
        assert SignalType.VALUE_INVESTING == "value_investing"
        assert SignalType.INTRADAY == "intraday"
        assert len(list(SignalType)) == 5

    def test_risk_level_values(self) -> None:
        assert RiskLevel.LOW == "low"
        assert RiskLevel.MEDIUM == "medium"
        assert RiskLevel.HIGH == "high"
        assert RiskLevel.CRITICAL == "critical"


# ── calculate_atr ──────────────────────────────────────────────────────


class TestCalculateAtr:
    def test_insufficient_data_returns_zero(self) -> None:
        """行数 < period + 1 → 0.0"""
        df = _ohlcv_df(DEFAULT_ATR_PERIOD)  # 14 行 < 15
        assert calculate_atr(df, period=DEFAULT_ATR_PERIOD) == 0.0

    def test_all_equal_prices_returns_zero(self) -> None:
        """high=low=close → true range 全为 0 → ATR 为 0.0"""
        df = pd.DataFrame({"high": [100.0] * 30, "low": [100.0] * 30, "close": [100.0] * 30})
        assert calculate_atr(df, period=DEFAULT_ATR_PERIOD) == 0.0

    def test_normal_calculation_returns_float(self) -> None:
        df = _ohlcv_df(60)
        atr = calculate_atr(df, period=DEFAULT_ATR_PERIOD)
        assert isinstance(atr, float)
        assert atr >= 0.0


# ── calculate_position_size ────────────────────────────────────────────


class TestCalculatePositionSize:
    def test_basic_valid_position(self) -> None:
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=1.0,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.SIDEWAYS,
            signal_score=0.5,
            ticker=None,
        )
        assert result.shares > 0
        assert result.stop_loss_price < 10.0
        assert result.take_profit_price > 10.0
        assert result.risk_reward_ratio == 3.0
        assert result.max_loss_pct > 0.0
        assert 0.0 <= result.confidence <= 1.0
        assert result.position_pct > 0.0

    def test_invalid_atr_returns_zero(self) -> None:
        """atr=0 → 止损距离为 0，返回空仓结果"""
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=0.0,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.SIDEWAYS,
            ticker=None,
        )
        assert result.shares == 0
        assert result.position_pct == 0.0
        assert result.confidence == 0.0
        assert result.atr == 0.0

    def test_invalid_entry_price_returns_zero(self) -> None:
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=0.0,
            atr=1.0,
            ticker=None,
        )
        assert result.shares == 0
        assert result.position_pct == 0.0

    def test_position_cap_respected(self) -> None:
        """巨额风险金额也被单只最大仓位与市场状态仓位上限双重约束"""
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=0.01,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.BULL,
            signal_score=1.0,
            ticker=None,
        )
        max_allowed = 1_000_000.0 * min(0.10, 0.95)
        assert result.position_value <= max_allowed + 1.0
        assert result.position_pct <= 0.10 + 1e-6

    def test_different_signal_types_different_rr(self) -> None:
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=1.0,
            signal_type=SignalType.VALUE_INVESTING,
            market_state=MarketState.SIDEWAYS,
            ticker=None,
        )
        assert result.risk_reward_ratio == 2.0

    def test_risk_per_share_equals_stop_distance(self) -> None:
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=1.0,
            ticker=None,
        )
        assert result.risk_per_share == pytest.approx(1.0 * 2.0 * 2.0 * 2.0)  # atr*params*state_mult


# ── calculate_stop_loss ────────────────────────────────────────────────


class TestCalculateStopLoss:
    def test_initial_stop_loss(self) -> None:
        """无当前价时返回初始止损：entry - atr * mult * state_mult"""
        result = calculate_stop_loss(
            entry_price=100.0,
            atr=5.0,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.SIDEWAYS,
        )
        # atr_mult = 2.0 * 2.0 = 4.0 → stop = 100 - 5*4 = 80
        assert result.stop_loss_price == pytest.approx(80.0)
        assert result.trailing_activated is False
        assert result.trailing_price is None

    def test_trailing_stop_activated(self) -> None:
        """盈利超过激活阈值后启动移动止损，且只上移不下移"""
        result = calculate_stop_loss(
            entry_price=100.0,
            atr=5.0,
            current_price=110.0,
            highest_since_entry=110.0,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.SIDEWAYS,
        )
        assert result.trailing_activated is True
        assert result.trailing_price is not None
        assert result.stop_loss_price >= 80.0  # 只上移，不低于初始止损

    def test_trailing_stop_not_activated(self) -> None:
        """盈利未达激活阈值 → 维持初始止损"""
        result = calculate_stop_loss(
            entry_price=100.0,
            atr=5.0,
            current_price=102.0,
            highest_since_entry=102.0,
            signal_type=SignalType.TREND_FOLLOWING,
            market_state=MarketState.SIDEWAYS,
        )
        assert result.trailing_activated is False
        assert result.stop_loss_price == pytest.approx(80.0)


# ── calculate_take_profit ──────────────────────────────────────────────


class TestCalculateTakeProfit:
    def test_main_take_profit(self) -> None:
        """TREND_FOLLOWING: atr_mult_tp=6.0 → 止盈距离 = 5*6 = 30"""
        result = calculate_take_profit(
            entry_price=100.0,
            atr=5.0,
            signal_type=SignalType.TREND_FOLLOWING,
        )
        assert result.take_profit_price == pytest.approx(130.0)
        assert result.take_profit_pct == pytest.approx(0.3)
        assert result.risk_reward_ratio == 3.0

    def test_partial_levels(self) -> None:
        result = calculate_take_profit(
            entry_price=100.0,
            atr=5.0,
            signal_type=SignalType.TREND_FOLLOWING,
        )
        levels = result.partial_levels
        assert len(levels) == 3
        assert levels[0] == {"ratio": 0.3, "rr": 1.0, "price": 110.0}
        assert levels[1] == {"ratio": 0.3, "rr": 2.0, "price": 120.0}
        assert levels[2] == {"ratio": 0.4, "rr": 3.0, "price": 130.0}


# ── check_portfolio_risk ───────────────────────────────────────────────


class TestCheckPortfolioRisk:
    def test_empty_positions(self) -> None:
        report = check_portfolio_risk([], 1_000_000.0)
        assert report.total_positions == 0
        assert report.total_value == 1_000_000.0
        assert report.max_drawdown_pct == 0.0
        assert report.var_95 == 0.0

    def test_single_concentration_high(self) -> None:
        report = check_portfolio_risk(
            [{"ticker": "A", "market_value": 150_000.0}],
            1_000_000.0,
        )
        assert any(a.metric == "max_single_concentration" and a.level == RiskLevel.HIGH for a in report.alerts)

    def test_single_concentration_medium(self) -> None:
        report = check_portfolio_risk(
            [{"ticker": "A", "market_value": 110_000.0}],
            1_000_000.0,
        )
        assert any(a.metric == "max_single_concentration" and a.level == RiskLevel.MEDIUM for a in report.alerts)

    def test_sector_concentration_high(self) -> None:
        report = check_portfolio_risk(
            [
                {"ticker": "A", "market_value": 300_000.0},
                {"ticker": "B", "market_value": 300_000.0},
            ],
            1_000_000.0,
            sector_map={"A": "金融", "B": "金融"},
        )
        assert any(
            a.metric is not None and "sector_concentration" in a.metric and a.level == RiskLevel.HIGH
            for a in report.alerts
        )

    def test_cash_ratio_low(self) -> None:
        report = check_portfolio_risk(
            [{"ticker": "A", "market_value": 1_000_000.0}],
            1_000_000.0,
        )
        assert any(a.metric == "cash_ratio" and a.level == RiskLevel.HIGH for a in report.alerts)

    def test_cash_ratio_high(self) -> None:
        report = check_portfolio_risk([], 1_000_000.0)
        assert any(a.metric == "cash_ratio" and a.level == RiskLevel.MEDIUM for a in report.alerts)

    def test_bear_state_escalates_alerts(self) -> None:
        """熊市下 MEDIUM 预警升级为 HIGH"""
        normal = check_portfolio_risk(
            [{"ticker": "A", "market_value": 110_000.0}],
            1_000_000.0,
            market_state=MarketState.SIDEWAYS,
        )
        bear = check_portfolio_risk(
            [{"ticker": "A", "market_value": 110_000.0}],
            1_000_000.0,
            market_state=MarketState.BEAR,
        )
        normal_levels = {a.metric: a.level for a in normal.alerts}
        bear_levels = {a.metric: a.level for a in bear.alerts}
        assert bear_levels["max_single_concentration"] == RiskLevel.HIGH
        assert normal_levels["max_single_concentration"] == RiskLevel.MEDIUM


# ── assess_signal_risk ─────────────────────────────────────────────────


class TestAssessSignalRisk:
    def test_low_technical_score(self) -> None:
        level, alerts = assess_signal_risk(
            "sh.600519",
            SignalType.TREND_FOLLOWING,
            technical_score=0.2,
            market_state=MarketState.SIDEWAYS,
        )
        assert level == RiskLevel.HIGH
        assert any(a.metric == "technical_score" for a in alerts)

    def test_high_technical_score_low_risk(self) -> None:
        level, alerts = assess_signal_risk(
            "sh.600519",
            SignalType.TREND_FOLLOWING,
            technical_score=0.8,
            market_state=MarketState.SIDEWAYS,
        )
        assert level == RiskLevel.LOW
        assert len(alerts) == 0

    def test_fundamental_score_low(self) -> None:
        level, alerts = assess_signal_risk(
            "sh.600519",
            SignalType.TREND_FOLLOWING,
            technical_score=0.8,
            fundamental_score=0.2,
            market_state=MarketState.SIDEWAYS,
        )
        assert level == RiskLevel.HIGH
        assert any(a.metric == "fundamental_score" for a in alerts)

    def test_high_risk_signal_type(self) -> None:
        level, _ = assess_signal_risk(
            "sh.600519",
            SignalType.INTRADAY,
            technical_score=0.8,
            market_state=MarketState.BULL,
        )
        # 0.0 + 0.1( intraday ) + 0.0( bull ) = 0.1 → LOW
        assert level == RiskLevel.LOW

    def test_bear_market_raises_risk(self) -> None:
        level, alerts = assess_signal_risk(
            "sh.600519",
            SignalType.TREND_FOLLOWING,
            technical_score=0.8,
            market_state=MarketState.BEAR,
        )
        assert any(a.metric == "market_state" for a in alerts)
        # 0.0 + 0.0 + 0.2( bear ) = 0.2 → MEDIUM
        assert level == RiskLevel.MEDIUM

    def test_critical_combination(self) -> None:
        """低技术面 + 高风险信号 + 熊市 → CRITICAL"""
        level, _ = assess_signal_risk(
            "sh.600519",
            SignalType.INTRADAY,
            technical_score=0.2,
            market_state=MarketState.BEAR,
        )
        # 0.4 + 0.1 + 0.2 = 0.7 → CRITICAL
        assert level == RiskLevel.CRITICAL

    def test_sideways_small_risk(self) -> None:
        level, _ = assess_signal_risk(
            "sh.600519",
            SignalType.TREND_FOLLOWING,
            technical_score=0.8,
            market_state=MarketState.SIDEWAYS,
        )
        # 0.0 + 0.0 + 0.1( sideways ) = 0.1 → LOW
        assert level == RiskLevel.LOW
