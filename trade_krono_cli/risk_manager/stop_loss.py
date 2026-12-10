"""trade_krono_cli.risk_manager.stop_loss — 止损价位计算（含移动止损）。"""

from __future__ import annotations

from trade_krono_cli.market_state import MarketState, get_stop_loss_multiplier_for_state

from .enums import SignalType
from .models import StopLossResult
from .params import (
    DEFAULT_TRAILING_ACTIVATION_PCT,
    DEFAULT_TRAILING_CALLBACK_PCT,
    SIGNAL_TYPE_PARAMS,
)


def calculate_stop_loss(
    entry_price: float,
    atr: float,
    signal_type: SignalType = SignalType.TREND_FOLLOWING,
    market_state: MarketState | str = MarketState.SIDEWAYS,
    current_price: float | None = None,
    highest_since_entry: float | None = None,
) -> StopLossResult:
    """
    计算止损价位，支持移动止损。

    Args:
        entry_price: 入场价
        atr: 当前 ATR
        signal_type: 信号类型
        market_state: 市场状态
        current_price: 当前价（用于移动止损）
        highest_since_entry: 入场后最高价（用于移动止损）

    Returns:
        StopLossResult
    """
    params = SIGNAL_TYPE_PARAMS.get(signal_type, SIGNAL_TYPE_PARAMS[SignalType.TREND_FOLLOWING])
    state_str = market_state.value if isinstance(market_state, MarketState) else str(market_state)
    atr_mult = params["atr_mult_sl"] * get_stop_loss_multiplier_for_state(state_str)

    # 初始止损
    initial_stop = entry_price - atr * atr_mult

    trailing_activated = False
    trailing_price = None

    # 移动止损逻辑
    if current_price is not None and highest_since_entry is not None:
        profit_pct = (highest_since_entry - entry_price) / entry_price
        activation_pct = DEFAULT_TRAILING_ACTIVATION_PCT

        if profit_pct >= activation_pct:
            trailing_activated = True
            # 移动止损：最高价 - ATR * 回撤倍数
            callback_mult = params.get(
                "trailing_callback_mult",
                DEFAULT_TRAILING_CALLBACK_PCT / (atr / entry_price) if atr > 0 else 1.5,
            )
            trailing_price = highest_since_entry - atr * callback_mult
            # 止损只能上移，不能下移
            final_stop = max(initial_stop, trailing_price)
        else:
            final_stop = initial_stop
    else:
        final_stop = initial_stop

    stop_loss_pct = (entry_price - final_stop) / entry_price if entry_price > 0 else 0.0

    return StopLossResult(
        stop_loss_price=round(final_stop, 2),
        stop_loss_pct=round(stop_loss_pct, 4),
        atr=round(atr, 4),
        atr_multiplier=round(atr_mult, 2),
        trailing_activated=trailing_activated,
        trailing_price=round(trailing_price, 2) if trailing_price else None,
    )


__all__ = [
    "calculate_stop_loss",
]
