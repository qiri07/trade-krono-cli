"""trade_krono_cli.risk_manager.take_profit — 止盈价位计算（含分批止盈）。"""

from __future__ import annotations

from trade_krono_cli.risk_manager.enums import SignalType
from trade_krono_cli.risk_manager.models import TakeProfitResult
from trade_krono_cli.risk_manager.params import SIGNAL_TYPE_PARAMS


def calculate_take_profit(
    entry_price: float,
    atr: float,
    signal_type: SignalType = SignalType.TREND_FOLLOWING,
    current_price: float | None = None,
) -> TakeProfitResult:
    """
    计算止盈价位，支持分批止盈。

    默认分批止盈策略：
    - 30% 仓位在 1:1 盈亏比
    - 30% 仓位在 1:2 盈亏比
    - 40% 仓位在目标盈亏比（趋势跟踪 1:3，其他 1:2.5）
    """
    params = SIGNAL_TYPE_PARAMS.get(signal_type, SIGNAL_TYPE_PARAMS[SignalType.TREND_FOLLOWING])
    rr_ratio = params["rr_ratio"]

    atr_mult_tp = params["atr_mult_tp"]
    take_profit_distance = atr * atr_mult_tp
    main_take_profit = entry_price + take_profit_distance

    # 分批止盈档位
    partial_levels = [
        {"ratio": 0.3, "rr": 1.0, "price": round(entry_price + atr * atr_mult_tp * (1.0 / rr_ratio), 2)},
        {"ratio": 0.3, "rr": 2.0, "price": round(entry_price + atr * atr_mult_tp * (2.0 / rr_ratio), 2)},
        {"ratio": 0.4, "rr": rr_ratio, "price": round(main_take_profit, 2)},
    ]

    take_profit_pct = (main_take_profit - entry_price) / entry_price if entry_price > 0 else 0.0

    return TakeProfitResult(
        take_profit_price=round(main_take_profit, 2),
        take_profit_pct=round(take_profit_pct, 4),
        risk_reward_ratio=rr_ratio,
        partial_levels=partial_levels,
    )


__all__ = [
    "calculate_take_profit",
]
