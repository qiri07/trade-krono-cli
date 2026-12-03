"""trading_constraints.price_cage — 连续竞价价格笼子校验。

A 股连续竞价阶段的价格笼子规则：
  - 买入申报价 ≤ 基准价 × 102%（超出笼子即废单/暂存）
  - 卖出申报价 ≥ 基准价 × 98%

基准价通常为最新成交价（或最优五档即时成交价）。超出笼子的申报不会
即时成交，属于执行层约束——本模块供生成执行建议/下单前校验使用。
"""

from __future__ import annotations

from trade_krono_cli.constraints_config import ConstraintConfig
from trade_krono_cli.trading_constraints.types import TradingConstraintResult

# 价格笼子倍数（连续竞价）
BUY_CAGE_MULTIPLIER = 1.02
SELL_CAGE_MULTIPLIER = 0.98


def check_price_cage(
    order_price: float,
    reference_price: float,
    direction: str,
    config: ConstraintConfig | None = None,
) -> TradingConstraintResult:
    """校验申报价是否落在价格笼子内。

    Parameters
    ----------
    order_price : 申报价格
    reference_price : 基准价（最新成交价等）
    direction : "buy" 或 "sell"（其他值按买入处理）
    config : 约束配置（预留，当前规则为交易所硬规定不可配置）

    Returns
    -------
    TradingConstraintResult
      - allowed=False + reason="PRICE_CAGE" 表示超出笼子，订单不会即时成交
      - cage_upper / cage_lower 记录笼子边界

    """
    if config is None:
        config = ConstraintConfig()

    if reference_price <= 0 or order_price <= 0:
        return TradingConstraintResult(
            symbol="",
            allowed=True,
            reason=None,
            cage_upper=None,
            cage_lower=None,
        )

    is_buy = direction != "sell"
    cage_upper = round(reference_price * (BUY_CAGE_MULTIPLIER if is_buy else 1.0), 2)
    cage_lower = round(reference_price * (SELL_CAGE_MULTIPLIER if not is_buy else 1.0), 2)

    if is_buy and order_price > cage_upper:
        return TradingConstraintResult(
            symbol="",
            allowed=False,
            reason="PRICE_CAGE",
            cage_upper=cage_upper,
            cage_lower=cage_lower,
        )
    if not is_buy and order_price < cage_lower:
        return TradingConstraintResult(
            symbol="",
            allowed=False,
            reason="PRICE_CAGE",
            cage_upper=cage_upper,
            cage_lower=cage_lower,
        )
    return TradingConstraintResult(
        symbol="",
        allowed=True,
        reason=None,
        cage_upper=cage_upper,
        cage_lower=cage_lower,
    )
