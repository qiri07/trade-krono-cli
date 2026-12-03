"""风险管理模块。

提供单只股票仓位计算、止损/止盈、组合级风控、持仓监控等功能。
支持根据市场状态、波动率、信号强度动态调整风控参数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

import pandas as pd
from loguru import logger

from trade_krono_cli.market_state import (
    MarketState,
    get_position_limit_for_state,
    get_stop_loss_multiplier_for_state,
)
from trade_krono_cli.trading_constraints.lot import round_shares_to_lot


class SignalType(str, Enum):
    """信号类型，影响风控参数。"""
    TREND_FOLLOWING = "trend_following"     # 趋势跟踪（双均线、MACD、三线共振）
    MEAN_REVERSION = "mean_reversion"       # 均值回归（超跌反弹、底部形态）
    BREAKOUT = "breakout"                    # 突破（缠论三买、缠论笔向上、启动信号）
    VALUE_INVESTING = "value_investing"     # 价值投资（巴菲特、六维选股）
    INTRADAY = "intraday"                    # 盘中短线


class RiskLevel(str, Enum):
    """风险等级。"""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class PositionSizingResult:
    """仓位计算结果。"""
    position_pct: float          # 建议仓位占总资金比例 (0-1)
    position_value: float        # 建议仓位金额
    shares: int                  # 建议买入股数（按板块申报单位取整：主板 100 股倍数/科创板 200 股起）
    risk_per_share: float        # 每股风险金额
    stop_loss_price: float       # 止损价
    take_profit_price: float     # 止盈价
    atr: float                   # ATR 值
    risk_reward_ratio: float     # 盈亏比
    max_loss_pct: float          # 最大亏损占总资金比例
    confidence: float            # 0-1 置信度


@dataclass
class StopLossResult:
    """止损计算结果。"""
    stop_loss_price: float
    stop_loss_pct: float         # 止损幅度
    atr: float
    atr_multiplier: float
    trailing_activated: bool = False
    trailing_price: float | None = None


@dataclass
class TakeProfitResult:
    """止盈计算结果。"""
    take_profit_price: float
    take_profit_pct: float       # 止盈幅度
    risk_reward_ratio: float
    partial_levels: list[dict] = field(default_factory=list)  # 分批止盈档位


@dataclass
class RiskAlert:
    """风险预警。"""
    level: RiskLevel
    message: str
    ticker: str | None = None
    metric: str | None = None
    value: float | None = None
    threshold: float | None = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class PortfolioRiskReport:
    """组合风险报告。"""
    total_value: float
    total_positions: int
    alerts: list[RiskAlert]
    sector_exposure: dict[str, float]      # 行业敞口
    factor_exposure: dict[str, float]      # 因子敞口
    max_drawdown_pct: float
    var_95: float                          # 95% VaR
    correlation_risk: float                # 相关性风险
    liquidity_risk: float                  # 流动性风险
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


# ── 默认风控参数 ───────────────────────────────────────────────────────────────

DEFAULT_RISK_PER_TRADE = 0.02          # 单笔风险上限 2% 总资金
DEFAULT_MAX_POSITION_PCT = 0.10        # 单只最大仓位 10%
DEFAULT_RISK_REWARD_RATIO = 2.5        # 目标盈亏比 1:2.5
DEFAULT_ATR_PERIOD = 14
DEFAULT_ATR_MULTIPLIER_SL = 2.0        # 止损 ATR 倍数
DEFAULT_ATR_MULTIPLIER_TP = 5.0        # 止盈 ATR 倍数
DEFAULT_TRAILING_ACTIVATION_PCT = 0.03 # 移动止盈激活阈值 3%
DEFAULT_TRAILING_CALLBACK_PCT = 0.015  # 移动止盈回撤 1.5%

# 信号类型对应的风控参数调整
SIGNAL_TYPE_PARAMS: dict[SignalType, dict[str, float]] = {
    SignalType.TREND_FOLLOWING: {
        "risk_per_trade": 0.02,
        "max_position": 0.10,
        "rr_ratio": 3.0,
        "atr_mult_sl": 2.0,
        "atr_mult_tp": 6.0,
    },
    SignalType.MEAN_REVERSION: {
        "risk_per_trade": 0.015,
        "max_position": 0.08,
        "rr_ratio": 2.0,
        "atr_mult_sl": 1.5,
        "atr_mult_tp": 3.0,
    },
    SignalType.BREAKOUT: {
        "risk_per_trade": 0.02,
        "max_position": 0.10,
        "rr_ratio": 2.5,
        "atr_mult_sl": 1.5,
        "atr_mult_tp": 4.0,
    },
    SignalType.VALUE_INVESTING: {
        "risk_per_trade": 0.025,
        "max_position": 0.12,
        "rr_ratio": 2.0,
        "atr_mult_sl": 3.0,
        "atr_mult_tp": 4.0,
    },
    SignalType.INTRADAY: {
        "risk_per_trade": 0.01,
        "max_position": 0.05,
        "rr_ratio": 1.5,
        "atr_mult_sl": 1.0,
        "atr_mult_tp": 2.0,
    },
}


def calculate_atr(
    df: pd.DataFrame,
    period: int = DEFAULT_ATR_PERIOD,
) -> float:
    """计算 ATR (Average True Range)。

    Args:
        df: 包含 high, low, close 列的 DataFrame
        period: ATR 周期

    Returns:
        当前 ATR 值
    """
    if len(df) < period + 1:
        return 0.0

    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)

    prev_close = close.shift(1)

    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()

    true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = true_range.rolling(period).mean().iloc[-1]

    return float(atr) if not pd.isna(atr) else 0.0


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
            risk_reward_ratio=0.0,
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
    confidence = min(1.0, signal_score * 0.6 + utilization * 0.2 + min(params["rr_ratio"] / 3.0, 1.0) * 0.2)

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
            callback_mult = params.get("trailing_callback_mult", DEFAULT_TRAILING_CALLBACK_PCT / (atr / entry_price) if atr > 0 else 1.5)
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


def check_portfolio_risk(
    positions: list[dict[str, Any]],
    portfolio_value: float,
    market_state: MarketState | str = MarketState.SIDEWAYS,
    sector_map: dict[str, str] | None = None,
) -> PortfolioRiskReport:
    """
    组合级风险检查。

    检查项：
    - 单只/行业/因子集中度
    - 最大回撤估算
    - VaR (Value at Risk)
    - 相关性风险
    - 流动性风险
    """
    alerts = []
    total_position_value = 0.0

    # 统计敞口
    sector_exposure: dict[str, float] = {}
    factor_exposure: dict[str, float] = {}
    position_values = []

    for pos in positions:
        ticker = pos.get("ticker") or pos.get("code") or ""
        value = pos.get("market_value") or pos.get("position_value") or 0.0
        sector = sector_map.get(ticker, "未知") if sector_map else "未知"

        total_position_value += value
        position_values.append(value)
        sector_exposure[sector] = sector_exposure.get(sector, 0.0) + value

    # 1. 单只集中度检查
    max_single_pct = max(position_values) / portfolio_value if position_values else 0.0
    if max_single_pct > 0.12:
        alerts.append(RiskAlert(
            level=RiskLevel.HIGH,
            message=f"单只仓位过重: {max_single_pct:.1%} > 12%",
            metric="max_single_concentration",
            value=max_single_pct,
            threshold=0.12,
        ))
    elif max_single_pct > 0.10:
        alerts.append(RiskAlert(
            level=RiskLevel.MEDIUM,
            message=f"单只仓位偏重: {max_single_pct:.1%} > 10%",
            metric="max_single_concentration",
            value=max_single_pct,
            threshold=0.10,
        ))

    # 2. 行业集中度检查
    for sector, exp in sector_exposure.items():
        pct = exp / portfolio_value
        if pct > 0.25:
            alerts.append(RiskAlert(
                level=RiskLevel.HIGH,
                message=f"行业集中度过高: {sector} {pct:.1%} > 25%",
                ticker=None,
                metric=f"sector_concentration_{sector}",
                value=pct,
                threshold=0.25,
            ))
        elif pct > 0.20:
            alerts.append(RiskAlert(
                level=RiskLevel.MEDIUM,
                message=f"行业集中度偏高: {sector} {pct:.1%} > 20%",
                ticker=None,
                metric=f"sector_concentration_{sector}",
                value=pct,
                threshold=0.20,
            ))

    # 3. 现金比例检查
    cash_pct = 1.0 - total_position_value / portfolio_value
    if cash_pct < 0.05:
        alerts.append(RiskAlert(
            level=RiskLevel.HIGH,
            message=f"现金比例过低: {cash_pct:.1%} < 5%",
            metric="cash_ratio",
            value=cash_pct,
            threshold=0.05,
        ))
    elif cash_pct > 0.50:
        alerts.append(RiskAlert(
            level=RiskLevel.MEDIUM,
            message=f"现金比例过高: {cash_pct:.1%} > 50%，资金利用率低",
            metric="cash_ratio",
            value=cash_pct,
            threshold=0.50,
        ))

    # 4. 最大回撤估算（基于持仓历史波动）
    # 简化估算：假设各持仓相关性 0.5，加权波动率
    # 实际应用中应用历史净值序列计算
    max_drawdown_pct = 0.0
    if position_values:
        avg_vol = 0.02  # 假设日均波动 2%
        max_drawdown_pct = avg_vol * (len(positions) ** 0.5) * 10  # 粗略估算

    # 5. VaR 95% 估算（简化：正态分布假设）
    var_95 = 0.0
    if total_position_value > 0:
        portfolio_vol = 0.015  # 假设组合日波动 1.5%
        var_95 = portfolio_vol * 1.645 * (total_position_value / portfolio_value)  # 95% VaR

    # 6. 相关性风险（简化：持仓数越少相关性风险越高）
    correlation_risk = max(0.0, 1.0 - len(positions) / 20.0)  # 20只以上相关性风险低

    # 7. 流动性风险（简化：小市值股票权重）
    liquidity_risk = 0.0  # 需要市值数据计算

    # 市场状态调整预警级别
    state_str = market_state.value if isinstance(market_state, MarketState) else str(market_state)
    if state_str == "BEAR":
        # 熊市下调预警阈值
        for alert in alerts:
            if alert.level == RiskLevel.MEDIUM:
                alert.level = RiskLevel.HIGH
            elif alert.level == RiskLevel.LOW:
                alert.level = RiskLevel.MEDIUM

    return PortfolioRiskReport(
        total_value=portfolio_value,
        total_positions=len(positions),
        alerts=alerts,
        sector_exposure={k: round(v / portfolio_value, 4) for k, v in sector_exposure.items()},
        factor_exposure=factor_exposure,
        max_drawdown_pct=round(max_drawdown_pct, 4),
        var_95=round(var_95, 4),
        correlation_risk=round(correlation_risk, 4),
        liquidity_risk=round(liquidity_risk, 4),
    )


def assess_signal_risk(
    ticker: str,
    signal_type: SignalType,
    technical_score: float,       # 0-1 技术面评分
    fundamental_score: float | None = None,  # 0-1 基本面评分
    market_state: MarketState = MarketState.SIDEWAYS,
) -> tuple[RiskLevel, list[RiskAlert]]:
    """
    评估单只信号的风险等级。

    Returns:
        (overall_risk_level, alerts)
    """
    alerts = []
    risk_score = 0.0

    # 技术面评分权重
    if technical_score < 0.3:
        risk_score += 0.4
        alerts.append(RiskAlert(
            level=RiskLevel.HIGH,
            message=f"技术面评分过低: {technical_score:.2f}",
            ticker=ticker,
            metric="technical_score",
            value=technical_score,
            threshold=0.3,
        ))
    elif technical_score < 0.5:
        risk_score += 0.2
        alerts.append(RiskAlert(
            level=RiskLevel.MEDIUM,
            message=f"技术面评分偏弱: {technical_score:.2f}",
            ticker=ticker,
            metric="technical_score",
            value=technical_score,
            threshold=0.5,
        ))

    # 基本面评分（如有）
    if fundamental_score is not None and fundamental_score < 0.3:
        risk_score += 0.3
        alerts.append(RiskAlert(
            level=RiskLevel.HIGH,
            message=f"基本面评分过低: {fundamental_score:.2f}",
            ticker=ticker,
            metric="fundamental_score",
            value=fundamental_score,
            threshold=0.3,
        ))

    # 信号类型风险
    high_risk_signals = [SignalType.INTRADAY, SignalType.BREAKOUT]
    if signal_type in high_risk_signals:
        risk_score += 0.1

    # 市场状态风险
    if market_state == MarketState.BEAR:
        risk_score += 0.2
        alerts.append(RiskAlert(
            level=RiskLevel.MEDIUM,
            message="处于熊市环境，系统性风险较高",
            ticker=ticker,
            metric="market_state",
            value=1.0,
            threshold=0.0,
        ))
    elif market_state == MarketState.SIDEWAYS:
        risk_score += 0.1

    # 综合风险等级
    if risk_score >= 0.6:
        overall = RiskLevel.CRITICAL
    elif risk_score >= 0.4:
        overall = RiskLevel.HIGH
    elif risk_score >= 0.2:
        overall = RiskLevel.MEDIUM
    else:
        overall = RiskLevel.LOW

    return overall, alerts

