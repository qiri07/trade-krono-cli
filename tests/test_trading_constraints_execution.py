"""交易规则执行层约束测试：价格笼子 / 申报单位 / 新股首日价格范围 / 盘后交易窗口。

覆盖 A 股交易规则审查中低优先级四项：
  1. 连续竞价价格笼子（买入 ≤ 基准价×102%，卖出 ≥ 基准价×98%）
  2. 申报单位差异（主板 100 股倍数 / 科创板 200 股起、1 股递增）
  3. 新股上市首日申报价格范围（集合竞价 80%~120%，连续竞价 64%~144%）
  4. 盘后固定价格交易窗口（15:05-15:30）
"""

from __future__ import annotations

from datetime import datetime, timedelta

from trade_krono_cli.risk_manager import SignalType, calculate_position_size
from trade_krono_cli.trading_constraints import (
    check_price_cage,
    compute_first_day_price_range,
    round_shares_to_lot,
)

# ═══════════════════════════════════════════════════════════════════════════════
# 价格笼子
# ═══════════════════════════════════════════════════════════════════════════════


class TestPriceCage:
    def test_buy_within_cage(self) -> None:
        """买入价 ≤ 基准价×102% → 通过。"""
        r = check_price_cage(order_price=101.0, reference_price=100.0, direction="buy")
        assert r.allowed is True
        assert r.cage_upper == 102.0

    def test_buy_above_cage_rejected(self) -> None:
        """买入价 > 基准价×102% → 废单（不会即时成交）。"""
        r = check_price_cage(order_price=102.5, reference_price=100.0, direction="buy")
        assert r.allowed is False
        assert r.reason == "PRICE_CAGE"
        assert r.cage_upper == 102.0

    def test_buy_at_cage_boundary(self) -> None:
        """买入价 = 基准价×102% → 恰好在笼子上限，通过。"""
        r = check_price_cage(order_price=102.0, reference_price=100.0, direction="buy")
        assert r.allowed is True

    def test_sell_within_cage(self) -> None:
        """卖出价 ≥ 基准价×98% → 通过。"""
        r = check_price_cage(order_price=99.0, reference_price=100.0, direction="sell")
        assert r.allowed is True
        assert r.cage_lower == 98.0

    def test_sell_below_cage_rejected(self) -> None:
        """卖出价 < 基准价×98% → 废单。"""
        r = check_price_cage(order_price=97.5, reference_price=100.0, direction="sell")
        assert r.allowed is False
        assert r.reason == "PRICE_CAGE"
        assert r.cage_lower == 98.0

    def test_invalid_price_passes(self) -> None:
        """价格为 0/负数时不做笼子校验（交由其他环节）。"""
        r = check_price_cage(order_price=0.0, reference_price=100.0, direction="buy")
        assert r.allowed is True


# ═══════════════════════════════════════════════════════════════════════════════
# 申报单位
# ═══════════════════════════════════════════════════════════════════════════════


class TestOrderLot:
    def test_main_board_rounds_to_100(self) -> None:
        """主板：向下取整到 100 股整数倍。"""
        assert round_shares_to_lot(350.0, "sh.600519") == 300
        assert round_shares_to_lot(100.0, "sh.600519") == 100

    def test_main_board_below_min(self) -> None:
        """主板：不足 100 股 → 0。"""
        assert round_shares_to_lot(99.9, "sh.600519") == 0

    def test_star_market_min_200(self) -> None:
        """科创板：最小 200 股。"""
        assert round_shares_to_lot(199.0, "sh.688001") == 0
        assert round_shares_to_lot(200.0, "sh.688001") == 200

    def test_star_market_one_share_increment(self) -> None:
        """科创板：200 股以上按 1 股递增（非 100 整数倍）。"""
        assert round_shares_to_lot(253.7, "sh.688001") == 253
        assert round_shares_to_lot(201.0, "sh.688001") == 201

    def test_gem_uses_100_lot(self) -> None:
        """创业板：仍按 100 股整数倍。"""
        assert round_shares_to_lot(450.0, "sz.300001") == 400

    def test_default_no_ticker(self) -> None:
        """无 ticker 时按主板 100 股处理。"""
        assert round_shares_to_lot(250.0) == 200


# ═══════════════════════════════════════════════════════════════════════════════
# 新股首日价格范围
# ═══════════════════════════════════════════════════════════════════════════════


class TestFirstDayPriceRange:
    def test_continuous_phase(self) -> None:
        """连续竞价：发行价 64%~144%。"""
        low, high = compute_first_day_price_range(10.0, phase="continuous")
        assert low == 6.4
        assert high == 14.4

    def test_auction_phase(self) -> None:
        """集合竞价：发行价 80%~120%。"""
        low, high = compute_first_day_price_range(10.0, phase="auction")
        assert low == 8.0
        assert high == 12.0

    def test_default_phase_is_continuous(self) -> None:
        """默认 phase 为连续竞价。"""
        low, high = compute_first_day_price_range(5.0)
        assert low == 3.2
        assert high == 7.2

    def test_invalid_issue_price(self) -> None:
        """发行价无效 → (None, None)。"""
        assert compute_first_day_price_range(0.0) == (None, None)
        assert compute_first_day_price_range(-1.0) == (None, None)


# ═══════════════════════════════════════════════════════════════════════════════
# 盘后固定价格交易窗口
# ═══════════════════════════════════════════════════════════════════════════════


class TestPostCloseWindow:
    def _at(self, h: int, m: int, weekday: int = 2) -> datetime:
        """构造 datetime：2026-12-07（周一）起推 weekday 天，再设时分。"""
        base = datetime(2026, 12, 7)  # 2026-12-07 是周一
        return base + timedelta(days=weekday) + timedelta(hours=h, minutes=m)

    def test_within_window(self) -> None:
        """15:05-15:30 内 → True。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 10)) is True

    def test_at_window_start(self) -> None:
        """15:05 整 → True（含边界）。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 5)) is True

    def test_at_window_end(self) -> None:
        """15:30 整 → True（含边界）。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 30)) is True

    def test_before_window(self) -> None:
        """15:00-15:04 → False（尚未开盘盘后交易）。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 3)) is False

    def test_after_window(self) -> None:
        """15:31 之后 → False。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 31)) is False

    def test_weekend(self) -> None:
        """周末 → False（即使时间点落在窗口内）。"""
        from scripts._utils import is_post_close_trading_window

        assert is_post_close_trading_window(now=self._at(15, 10, weekday=5)) is False


# ═══════════════════════════════════════════════════════════════════════════════
# 仓位计算接入申报单位
# ═══════════════════════════════════════════════════════════════════════════════


class TestPositionSizingLot:
    def test_star_market_uses_200_lot(self) -> None:
        """科创板仓位按 200 股取整（而非 100）。"""
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=0.5,
            signal_type=SignalType.TREND_FOLLOWING,
            signal_score=1.0,
            ticker="sh.688001",
        )
        assert result.shares % 1 == 0  # 科创板允许 1 股递增
        assert result.shares >= 200 or result.shares == 0

    def test_main_board_uses_100_lot(self) -> None:
        """主板仓位按 100 股整数倍。"""
        result = calculate_position_size(
            portfolio_value=1_000_000.0,
            entry_price=10.0,
            atr=0.5,
            signal_type=SignalType.TREND_FOLLOWING,
            signal_score=1.0,
            ticker="sh.600519",
        )
        assert result.shares % 100 == 0
