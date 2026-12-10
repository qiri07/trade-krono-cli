"""trade_krono_cli.backtest_engine.signals — 交易信号计算。

从 backtest_engine.py 拆分，专门负责计算每日交易信号。
"""

from __future__ import annotations

from trade_krono_cli.backtest_models import (
    ATR_WINDOW,
    RESONANCE_SCORE_WEIGHT,
    STOP_LOSS_ATR_MULTIPLIER,
    TAKE_PROFIT_ATR_MULTIPLIER,
    TECH_SCORE_BUY_THRESHOLD,
    TECH_SCORE_SELL_THRESHOLD,
    TECH_SCORE_WEIGHT,
)
from trade_krono_cli.market_state import MarketState
from trade_krono_cli.risk_manager import SignalType


def calculate_signals(
    price_data: dict,
    date: str,
    market_state: MarketState | str = MarketState.SIDEWAYS,
) -> dict:
    """
    计算当日所有标的的交易信号。

    结合 factor_clusters.build_resonance_result（基于命中来源的共振得分）
    与 daily_analysis.analyze_stock（技术面评分）生成买入/卖出信号。

    Returns:
        {ticker: {"signal": 1/0/-1, "score": 0-1, "type": SignalType, "atr": float,
                  "stop_loss": float, "take_profit": float}}
    """
    from scripts.daily_analysis import analyze_stock  # noqa: PLC0415
    from trade_krono_cli.factor_clusters import build_resonance_result  # noqa: PLC0415

    signals: dict = {}
    for ticker, df in price_data.items():
        row = df[df["date"] == date]
        if row.empty:
            continue
        close_price = float(row.iloc[0]["close"])

        # 技术面分析
        res = analyze_stock(ticker, end_date=date)
        if res.get("status") != "ok":
            continue

        tech_score = res.get("score", 0) / 100.0
        signal = (
            1
            if tech_score > TECH_SCORE_BUY_THRESHOLD
            else (-1 if tech_score < TECH_SCORE_SELL_THRESHOLD else 0)
        )

        # 共振得分（基于命中来源，此处仅用 close_price 作为价格参考）
        _ms = market_state.value if isinstance(market_state, MarketState) else market_state
        resonance = build_resonance_result(ticker, [], market_state=_ms)
        resonance_score = resonance.final_score

        # 综合得分：技术面 70% + 共振 30%
        combined_score = TECH_SCORE_WEIGHT * tech_score + RESONANCE_SCORE_WEIGHT * resonance_score

        # 计算 ATR
        atr = 0.0
        if len(df) >= ATR_WINDOW:
            highs = df["high"].values
            lows = df["low"].values
            closes = df["close"].values
            trs = []
            for i in range(1, len(df)):
                tr = max(
                    highs[i] - lows[i],
                    abs(highs[i] - closes[i - 1]),
                    abs(lows[i] - closes[i - 1]),
                )
                trs.append(tr)
            atr = float(__import__("numpy").mean(trs[-ATR_WINDOW:])) if trs else 0.0

        signals[ticker] = {
            "signal": signal,
            "score": combined_score,
            "signal_type": SignalType.TREND_FOLLOWING.value,
            "atr": atr,
            "entry_price": close_price,
            "stop_loss": (
                close_price - STOP_LOSS_ATR_MULTIPLIER * atr if atr > 0 else None
            ),
            "take_profit": (
                close_price + TAKE_PROFIT_ATR_MULTIPLIER * atr if atr > 0 else None
            ),
        }
    return signals


__all__ = [
    "calculate_signals",
]
