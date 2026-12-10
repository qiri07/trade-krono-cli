"""trade_krono_cli.backtest_engine.results — 回测结果指标计算。

从 backtest_engine.py 拆分，专门负责计算绩效指标（夏普、卡玛、回撤、胜率等）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from trade_krono_cli.backtest_models import (
    KURTOSIS_MIN_SAMPLES,
    MIN_DATA_POINTS,
    PRICE_EPSILON,
    SKEWNESS_MIN_SAMPLES,
    TRADING_DAYS_PER_YEAR,
    VectorizedBacktestResult,
)


def calculate_results(engine) -> VectorizedBacktestResult:
    """计算回测结果指标。"""
    if not engine.daily_returns:
        return VectorizedBacktestResult(config=engine.config, trades=[], daily_snapshots=[])

    returns = np.array(engine.daily_returns)
    equity = np.array(engine.equity_curve)

    # 基础收益指标
    total_return = equity[-1] / equity[0] - 1
    trading_days = len(returns)
    years = trading_days / TRADING_DAYS_PER_YEAR
    annual_return = (1 + total_return) ** (1 / years) - 1 if years > 0 else 0

    volatility = returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR) if len(returns) > 1 else 0
    sharpe = (annual_return - 0.03) / volatility if volatility > 0 else 0  # 假设无风险利率 3%

    # 下行波动率
    downside_returns = returns[returns < 0]
    downside_vol = (
        downside_returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
        if len(downside_returns) > 1
        else 0
    )
    sortino = (annual_return - 0.03) / downside_vol if downside_vol > 0 else 0

    # 最大回撤
    equity_series = pd.Series(equity)
    running_max = equity_series.expanding().max()
    drawdown = (equity_series - running_max) / running_max
    max_drawdown = drawdown.min()
    max_dd_duration = 0
    current_duration = 0
    for dd in drawdown:
        if dd < 0:
            current_duration += 1
            max_dd_duration = max(max_dd_duration, current_duration)
        else:
            current_duration = 0

    calmar = annual_return / abs(max_drawdown) if max_drawdown < 0 else 0

    # 交易统计
    total_trades = len(engine.trades)
    winning_trades = [t for t in engine.trades if t.pnl > 0]
    losing_trades = [t for t in engine.trades if t.pnl <= 0]
    win_rate = len(winning_trades) / total_trades if total_trades > 0 else 0
    avg_win = np.mean([t.pnl for t in winning_trades]) if winning_trades else 0
    avg_loss = np.mean([t.pnl for t in losing_trades]) if losing_trades else 0
    profit_factor = (
        abs(sum(t.pnl for t in winning_trades) / sum(t.pnl for t in losing_trades))
        if losing_trades and sum(t.pnl for t in losing_trades) != 0
        else float("inf")
    )
    avg_holding = np.mean([t.holding_days for t in engine.trades]) if engine.trades else 0

    # 基准对比（从缓存读取的基准价格计算）
    benchmark_return = 0.0
    beta = 1.0
    information_ratio = 0.0
    alpha = 0.0
    if engine.benchmark_prices and len(engine.benchmark_prices) >= MIN_DATA_POINTS:
        sorted_bench_dates = sorted(engine.benchmark_prices.keys())
        bench_start = engine.benchmark_prices[sorted_bench_dates[0]]
        bench_end = engine.benchmark_prices[sorted_bench_dates[-1]]
        if bench_start > 0:
            benchmark_return = bench_end / bench_start - 1
            # 年化基准收益
            bench_years = len(sorted_bench_dates) / TRADING_DAYS_PER_YEAR
            bench_annual = (
                (1 + benchmark_return) ** (1 / bench_years) - 1
                if bench_years > 0
                else 0.0
            )
            # Beta: cov(asset_returns, bench_returns) / var(bench_returns)
            if len(returns) >= MIN_DATA_POINTS:
                # 构建基准日收益率（对齐到回测日期）
                bench_values = [
                    engine.benchmark_prices.get(s.date)
                    for s in engine.daily_snapshots
                    if s.date in engine.benchmark_prices
                ]
                if len(bench_values) >= MIN_DATA_POINTS:
                    bench_arr = np.array(bench_values, dtype=float)
                    bench_rets = np.diff(bench_arr) / bench_arr[:-1]
                    min_len = min(len(returns), len(bench_rets))
                    if min_len >= MIN_DATA_POINTS:
                        asset_rets = returns[:min_len]
                        bench_rets = bench_rets[:min_len]
                        cov = float(np.cov(asset_rets, bench_rets)[0, 1])
                        bench_var = float(np.var(bench_rets))
                        beta = cov / bench_var if bench_var > PRICE_EPSILON else 1.0
                        # Information ratio
                        active_ret = asset_rets - bench_rets
                        te = float(np.std(active_ret)) if len(active_ret) > 1 else 0.0
                        information_ratio = (
                            float(np.mean(active_ret)) / te * np.sqrt(TRADING_DAYS_PER_YEAR)
                            if te > PRICE_EPSILON
                            else 0.0
                        )
            alpha = annual_return - bench_annual

    # 成本分析
    total_commission = sum(t.commission for t in engine.trades)
    total_tax = sum(t.tax for t in engine.trades)
    total_slippage = sum(t.slippage_cost for t in engine.trades)
    total_cost = total_commission + total_tax + total_slippage
    total_cost_ratio = total_cost / engine.config.initial_capital

    # 风险指标
    var_95 = np.percentile(returns, 5) if len(returns) > 0 else 0
    var_99 = np.percentile(returns, 1) if len(returns) > 0 else 0
    skewness = float(pd.Series(returns).skew()) if len(returns) > SKEWNESS_MIN_SAMPLES - 1 else 0
    kurtosis = float(pd.Series(returns).kurtosis()) if len(returns) > KURTOSIS_MIN_SAMPLES - 1 else 0

    # 月度/年度收益
    monthly_returns = {}
    yearly_returns = {}
    if engine.daily_snapshots:
        df = pd.DataFrame(
            [{"date": s.date, "return": s.daily_return} for s in engine.daily_snapshots]
        )
        df["date"] = pd.to_datetime(df["date"])
        df.set_index("date", inplace=True)
        monthly = df.resample("M").apply(lambda x: (1 + x).prod() - 1)
        yearly = df.resample("Y").apply(lambda x: (1 + x).prod() - 1)
        monthly_returns = {k.strftime("%Y-%m"): round(v, 4) for k, v in monthly["return"].items()}
        yearly_returns = {int(k.year): round(v, 4) for k, v in yearly["return"].items()}

    return VectorizedBacktestResult(
        config=engine.config,
        trades=engine.trades,
        daily_snapshots=engine.daily_snapshots,
        total_return=total_return,
        annual_return=annual_return,
        volatility=volatility,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        max_drawdown=max_drawdown,
        max_drawdown_duration=max_dd_duration,
        total_trades=total_trades,
        win_rate=win_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        profit_factor=profit_factor,
        avg_holding_days=avg_holding,
        benchmark_return=benchmark_return,
        alpha=alpha,
        beta=beta,
        information_ratio=information_ratio,
        total_commission=total_commission,
        total_tax=total_tax,
        total_slippage=total_slippage,
        total_cost_ratio=total_cost_ratio,
        var_95=var_95,
        var_99=var_99,
        skewness=skewness,
        kurtosis=kurtosis,
        daily_returns=[round(r, 6) for r in returns],
        monthly_returns=monthly_returns,
        yearly_returns=yearly_returns,
    )


__all__ = [
    "calculate_results",
]
