"""trade_krono_cli.risk_manager.position_sizing — ATR 动态仓位计算。"""

from __future__ import annotations

from loguru import logger

from trade_krono_cli.market_state import (
    MarketState,
    get_position_limit_for_state,
    get_stop_loss_multiplier_for_state,
)
from trade_krono_cli.trading_constraints.lot import round_shares_to_lot

from .enums import SignalType
from .models import PositionSizingResult
from .params import SIGNAL_TYPE_PARAMS


def calculate_position_size(
    portfolio_value: float,
    entry_price: float,
    atr: float,
    signal_type: SignalType = SignalType.TREND_FOLLOWING,
    market_state: MarketState | str = MarketState.SIDEWAYS,
    signal_score: float = 0.5,              # 信号强度 0-1
    volatility_adjustment: float = 1.0,     # 额外波动率调整因子
    ticker: str | None = None,             # 股票代码（用于申报单位取整：科创板 200 股起）
) -> PositionSizingResult:
    """
    计算建议仓位大小、止损止盈价位。

    基于 ATR 的动态仓位管理：
    - 风险金额 = 总资金 * 单笔风险% * 信号强度 * 波动率调整
    - 止损距离 = ATR * 倍数 * 市场状态调整
    - 股数 = 风险金额 / 止损距离（按板块申报单位取整：主板 100 股倍数，
      科创板 200 股起、1 股递增）
    - 仓位上限受单只最大仓位、市场状态仓位上限双重约束
    """
    # 获取信号类型参数
    params = SIGNAL_TYPE_PARAMS.get(signal_type, SIGNAL_TYPE_PARAMS[SignalType.TREND_FOLLOWING])

    # 市场状态调整
    state_str = market_state.value if isinstance(market_state, MarketState) else str(market_state)
    position_limit = get_position_limit_for_state(state_str)
    atr_mult_sl = params["atr_mult_sl"] * get_stop_loss_multiplier_for_state(state_str)

    # 基础风险金额
    base_risk_pct = params["risk_per_trade"]
    risk_pct = base_risk_pct * signal_score * volatility_adjustment
    risk_amount = portfolio_value * risk_pct

    # 止损距离
    stop_distance = atr * params["atr_mult_sl"] * atr_mult_sl

    if stop_distance <= 0 or entry_price <= 0:
        logger.warning(f"ATR 或价格无效，无法计算仓位: atr={atr}, entry={entry_price}")
        return PositionSizingResult(
            position_pct=0.0,
            position_value=0.0,
            shares=0,
            risk_per_share=0.0,
            stop_loss_price=0.0,
            take_profit_price=0.0,
            atr=atr,
            risk_reward_ratio=params["rr_ratio"],
            max_loss_pct=0.0,
            confidence=0.0,
        )

    # 理论股数
    raw_shares = risk_amount / stop_distance

    # 按板块申报单位取整（主板 100 股整数倍；科创板 200 股起、1 股递增）
    shares = round_shares_to_lot(raw_shares, ticker)

    if shares <= 0:
        return PositionSizingResult(
            position_pct=0.0,
            position_value=0.0,
            shares=0,
            risk_per_share=stop_distance,
            stop_loss_price=entry_price - stop_distance,
            take_profit_price=entry_price + stop_distance * params["rr_ratio"],
            atr=atr,
            risk_reward_ratio=params["rr_ratio"],
            max_loss_pct=0.0,
            confidence=0.0,
        )

    # 实际仓位价值
    position_value = shares * entry_price
    actual_position_pct = position_value / portfolio_value

    # 双重仓位上限检查
    max_allowed_value = portfolio_value * min(params["max_position"], position_limit)
    if position_value > max_allowed_value:
        # 压缩到上限（同样按板块申报单位取整）
        shares = round_shares_to_lot(max_allowed_value / entry_price, ticker)
        position_value = shares * entry_price
        actual_position_pct = position_value / portfolio_value

    # 实际风险金额
    actual_risk_amount = shares * stop_distance
    max_loss_pct = actual_risk_amount / portfolio_value

    # 止损止盈价
    stop_loss_price = round(entry_price - stop_distance, 2)
    take_profit_price = round(entry_price + stop_distance * params["rr_ratio"], 2)

    # 置信度：基于信号强度、仓位利用率、盈亏比
    utilization = actual_position_pct / min(params["max_position"], position_limit)
    confidence = min(
        1.0,
        signal_score * 0.6 + utilization * 0.2 + min(params["rr_ratio"] / 3.0, 1.0) * 0.2,
    )

    return PositionSizingResult(
        position_pct=round(actual_position_pct, 4),
        position_value=round(position_value, 2),
        shares=shares,
        risk_per_share=round(stop_distance, 2),
        stop_loss_price=stop_loss_price,
        take_profit_price=take_profit_price,
        atr=round(atr, 4),
        risk_reward_ratio=params["rr_ratio"],
        max_loss_pct=round(max_loss_pct, 4),
        confidence=round(confidence, 4),
    )


__all__ = [
    "calculate_position_size",
]
