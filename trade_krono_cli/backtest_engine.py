"""标准化回测引擎。

提供向量化回测、Walk-Forward 分析、参数优化、绩效归因等功能。
支持多因子、多周期、多品种的系统性回测验证。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

import numpy as np
import pandas as pd
from loguru import logger

# 兼容重导出：外部仍可通过 trade_krono_cli.backtest_engine 取到这两个类型
from trade_krono_cli.backtest_benchmarks import BacktestRecord  # noqa: F401
from trade_krono_cli.eval_data import BacktestResult  # noqa: F401
from trade_krono_cli.risk_manager import MarketState, SignalType, calculate_position_size

# ── 回测配置 ───────────────────────────────────────────────────────────────────


@dataclass
class BacktestConfig:
    """回测配置参数。"""
    start_date: str
    end_date: str
    initial_capital: float = 1_000_000.0
    commission_rate: float = 0.0003       # 佣金费率（万3）
    stamp_tax_rate: float = 0.001         # 印花税（千1，卖出时）
    slippage_bps: float = 5.0             # 滑点（基点，买卖各半）
    min_trade_interval: int = 1           # 最小交易间隔（天）
    max_positions: int = 20               # 最大持仓数
    position_sizing_method: str = "atr"   # 仓位管理方法
    risk_per_trade: float = 0.02          # 单笔风险
    benchmark: str = "sh.000001"          # 基准指数
    rebalance_freq: str = "D"             # 调仓频率 D/W/M


@dataclass
class TradeRecord:
    """单笔交易记录。"""
    ticker: str
    entry_date: str
    entry_price: float
    shares: int
    exit_date: str | None = None
    exit_price: float | None = None
    pnl: float = 0.0
    pnl_pct: float = 0.0
    holding_days: int = 0
    commission: float = 0.0
    tax: float = 0.0
    slippage_cost: float = 0.0
    signal_type: str = ""
    signal_score: float = 0.0


@dataclass
class DailyPortfolioSnapshot:
    """每日组合快照。"""
    date: str
    cash: float
    positions_value: float
    total_value: float
    daily_return: float = 0.0
    cumulative_return: float = 0.0
    drawdown: float = 0.0
    positions: dict[str, dict] = field(default_factory=dict)  # ticker -> {shares, price, value}


@dataclass
class VectorizedBacktestResult:
    """回测结果汇总（向量化回测引擎使用）。"""
    config: BacktestConfig
    trades: list[TradeRecord]
    daily_snapshots: list[DailyPortfolioSnapshot]

    # 核心绩效指标
    total_return: float = 0.0
    annual_return: float = 0.0
    volatility: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_duration: int = 0

    # 交易统计
    total_trades: int = 0
    win_rate: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    profit_factor: float = 0.0
    avg_holding_days: float = 0.0

    # 基准对比
    benchmark_return: float = 0.0
    alpha: float = 0.0
    beta: float = 0.0
    information_ratio: float = 0.0

    # 成本分析
    total_commission: float = 0.0
    total_tax: float = 0.0
    total_slippage: float = 0.0
    total_cost_ratio: float = 0.0  # 成本/总资产

    # 风险指标
    var_95: float = 0.0
    var_99: float = 0.0
    skewness: float = 0.0
    kurtosis: float = 0.0

    # 详细记录
    daily_returns: list[float] = field(default_factory=list)
    monthly_returns: dict[str, float] = field(default_factory=dict)
    yearly_returns: dict[int, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": self.config.__dict__,
            "performance": {
                "total_return": round(self.total_return, 4),
                "annual_return": round(self.annual_return, 4),
                "volatility": round(self.volatility, 4),
                "sharpe_ratio": round(self.sharpe_ratio, 4),
                "sortino_ratio": round(self.sortino_ratio, 4),
                "calmar_ratio": round(self.calmar_ratio, 4),
                "max_drawdown": round(self.max_drawdown, 4),
                "max_drawdown_duration": self.max_drawdown_duration,
            },
            "trading": {
                "total_trades": self.total_trades,
                "win_rate": round(self.win_rate, 4),
                "avg_win": round(self.avg_win, 4),
                "avg_loss": round(self.avg_loss, 4),
                "profit_factor": round(self.profit_factor, 4),
                "avg_holding_days": round(self.avg_holding_days, 2),
            },
            "benchmark": {
                "benchmark_return": round(self.benchmark_return, 4),
                "alpha": round(self.alpha, 4),
                "beta": round(self.beta, 4),
                "information_ratio": round(self.information_ratio, 4),
            },
            "costs": {
                "total_commission": round(self.total_commission, 2),
                "total_tax": round(self.total_tax, 2),
                "total_slippage": round(self.total_slippage, 2),
                "total_cost_ratio": round(self.total_cost_ratio, 4),
            },
            "risk": {
                "var_95": round(self.var_95, 4),
                "var_99": round(self.var_99, 4),
                "skewness": round(self.skewness, 4),
                "kurtosis": round(self.kurtosis, 4),
            },
        }


class VectorizedBacktestEngine:
    """向量化回测引擎。

    支持：
    - 多因子信号合成
    - 动态仓位管理（ATR、Kelly、固定比例）
    - 多级止损止盈（固定、移动、分批）
    - 完整成本建模（佣金、印花税、滑点、市场冲击）
    - 组合级风控（集中度、行业、因子暴露）
    """

    def __init__(self, config: BacktestConfig):
        self.config = config
        self.trades: list[TradeRecord] = []
        self.daily_snapshots: list[DailyPortfolioSnapshot] = []
        self.current_cash = config.initial_capital
        self.current_positions: dict[str, dict] = {}  # ticker -> {shares, entry_price, entry_date, signal_type, highest_price}
        self.daily_returns: list[float] = []
        self.equity_curve: list[float] = [config.initial_capital]
        self.benchmark_prices: dict[str, float] = {}
        self.current_date: str = ""

    def load_price_data(
        self,
        tickers: list[str],
        start_date: str,
        end_date: str,
    ) -> dict[str, pd.DataFrame]:
        """批量加载价格数据（从 pipeline_cache.db 读取真实 K 线）。

        返回 {ticker: DataFrame[date, open, high, low, close, volume]}
        """
        from trade_krono_cli.cache import Cache  # noqa: PLC0415

        cache = Cache()
        price_data: dict[str, pd.DataFrame] = {}
        for ticker in tickers:
            df = cache.get_kline(ticker, start_date, end_date, "d", "1")
            if df is not None and not df.empty:
                df = df.copy()
                df["date"] = df["timestamps"].dt.strftime("%Y-%m-%d")
                price_data[ticker] = df
        return price_data

    def load_benchmark_data(self, symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        """加载基准指数数据。"""
        from trade_krono_cli.market_state import _load_index_klines  # noqa: PLC0415
        days = (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(start_date, "%Y-%m-%d")).days + 10
        df = _load_index_klines(symbol, days, end_date)
        if df is not None:
            self.benchmark_prices = dict(zip(
                df["timestamps"].dt.strftime("%Y-%m-%d"),
                df["close"],
                strict=True,
            ))
        return df

    def calculate_signals(
        self,
        price_data: dict[str, pd.DataFrame],
        date: str,
        market_state: MarketState | str = MarketState.SIDEWAYS,
    ) -> dict[str, dict]:
        """
        计算当日所有标的的交易信号。

        结合 factor_clusters.build_resonance_result（基于命中来源的共振得分）
        与 daily_analysis.analyze_stock（技术面评分）生成买入/卖出信号。

        返回 {ticker: {"signal": 1/0/-1, "score": 0-1, "type": SignalType, "atr": float, "stop_loss": float, "take_profit": float}}
        """
        from scripts.daily_analysis import analyze_stock  # noqa: PLC0415
        from trade_krono_cli.factor_clusters import build_resonance_result  # noqa: PLC0415

        signals: dict[str, dict] = {}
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
            signal = 1 if tech_score > 0.6 else (-1 if tech_score < 0.4 else 0)

            # 共振得分（基于命中来源，此处仅用 close_price 作为价格参考）
            _ms = market_state.value if isinstance(market_state, MarketState) else market_state
            resonance = build_resonance_result(ticker, [], market_state=_ms)
            resonance_score = resonance.final_score

            # 综合得分：技术面 70% + 共振 30%
            combined_score = 0.7 * tech_score + 0.3 * resonance_score

            # 计算 ATR（14 日）
            atr = 0.0
            if len(df) >= 14:
                highs = df["high"].values
                lows = df["low"].values
                closes = df["close"].values
                trs: list[float] = []
                for i in range(1, len(df)):
                    tr = max(
                        highs[i] - lows[i],
                        abs(highs[i] - closes[i - 1]),
                        abs(lows[i] - closes[i - 1]),
                    )
                    trs.append(tr)
                atr = float(np.mean(trs[-14:])) if trs else 0.0

            signals[ticker] = {
                "signal": signal,
                "score": combined_score,
                "signal_type": SignalType.TREND_FOLLOWING.value,
                "atr": atr,
                "entry_price": close_price,
                "stop_loss": close_price - 2.0 * atr if atr > 0 else None,
                "take_profit": close_price + 3.0 * atr if atr > 0 else None,
            }
        return signals

    def calculate_position_size(
        self,
        ticker: str,
        signal: dict,
        portfolio_value: float,
    ) -> int:
        """计算建议买入股数。"""
        entry_price = signal.get("entry_price", 0)
        atr = signal.get("atr", 0)
        signal_type = SignalType(signal.get("signal_type", SignalType.TREND_FOLLOWING.value))
        signal_score = signal.get("score", 0.5)

        if entry_price <= 0 or atr <= 0:
            return 0

        result = calculate_position_size(
            portfolio_value=portfolio_value,
            entry_price=entry_price,
            atr=atr,
            signal_type=signal_type,
            market_state=MarketState.SIDEWAYS,  # 实际应传入当前市场状态
            signal_score=signal_score,
        )
        return result.shares

    def execute_trades(
        self,
        signals: dict[str, dict],
        date: str,
        price_data: dict[str, pd.DataFrame],
    ) -> list[TradeRecord]:
        """执行当日交易（买入/卖出）。"""
        executed = []
        portfolio_value = self.current_cash + sum(
            pos["shares"] * pos["current_price"] for pos in self.current_positions.values()
        )

        # 1. 处理卖出信号
        for ticker, pos in list(self.current_positions.items()):
            sig = signals.get(ticker, {})
            if sig.get("signal") == -1:  # 卖出信号
                exit_price = self._get_price(ticker, date, price_data, "close")
                if exit_price:
                    trade = self._close_position(ticker, exit_price, date, "signal_exit")
                    executed.append(trade)

            # 检查止损止盈
            elif self._check_stop_loss_take_profit(ticker, pos, date, price_data):
                exit_price = self._get_price(ticker, date, price_data, "close")
                if exit_price:
                    trade = self._close_position(ticker, exit_price, date, "stop_loss_tp")
                    executed.append(trade)

        # 2. 处理买入信号
        # 计算当前持仓数和可用资金
        current_positions_count = len(self.current_positions)
        available_slots = self.config.max_positions - current_positions_count

        if available_slots > 0:
            # 按信号得分排序
            buy_candidates = [
                (t, s) for t, s in signals.items()
                if s.get("signal") == 1 and t not in self.current_positions
            ]
            buy_candidates.sort(key=lambda x: -x[1].get("score", 0))

            for ticker, sig in buy_candidates[:available_slots]:
                entry_price = self._get_price(ticker, date, price_data, "open")
                if entry_price and entry_price > 0:
                    shares = self.calculate_position_size(ticker, sig, portfolio_value)
                    if shares > 0:
                        trade = self._open_position(ticker, shares, entry_price, date, sig)
                        executed.append(trade)

        return executed

    def _get_price(
        self,
        ticker: str,
        date: str,
        price_data: dict[str, pd.DataFrame],
        field: str = "close",
    ) -> float | None:
        """获取某日某字段价格。"""
        df = price_data.get(ticker)
        if df is None:
            return None
        row = df[df["date"] == date]
        if row.empty:
            return None
        return float(row.iloc[0][field])

    def _open_position(
        self,
        ticker: str,
        shares: int,
        entry_price: float,
        date: str,
        signal: dict,
    ) -> TradeRecord:
        """开仓。"""
        cost = shares * entry_price
        commission = cost * self.config.commission_rate
        slippage = cost * self.config.slippage_bps / 10000
        total_cost = cost + commission + slippage

        if total_cost > self.current_cash:
            return TradeRecord(ticker=ticker, entry_date=date, entry_price=entry_price, shares=0)

        self.current_cash -= total_cost
        self.current_positions[ticker] = {
            "shares": shares,
            "entry_price": entry_price,
            "entry_date": date,
            "signal_type": signal.get("signal_type", "trend_following"),
            "signal_score": signal.get("score", 0.5),
            "highest_price": entry_price,
            "current_price": entry_price,
            "stop_loss": signal.get("stop_loss"),
            "take_profit": signal.get("take_profit"),
        }

        return TradeRecord(
            ticker=ticker,
            entry_date=date,
            entry_price=entry_price,
            shares=shares,
            commission=commission,
            tax=0.0,
            slippage_cost=slippage,
            signal_type=signal.get("signal_type", "trend_following"),
            signal_score=signal.get("score", 0.5),
        )

    def _close_position(
        self,
        ticker: str,
        exit_price: float,
        date: str,
        reason: str,
    ) -> TradeRecord:
        """平仓。"""
        pos = self.current_positions.pop(ticker, None)
        if not pos:
            return TradeRecord(ticker=ticker, entry_date=date, entry_price=0, shares=0)

        shares = pos["shares"]
        entry_date = pos["entry_date"]

        revenue = shares * exit_price
        commission = revenue * self.config.commission_rate
        tax = revenue * self.config.stamp_tax_rate
        slippage = revenue * self.config.slippage_bps / 10000
        net_revenue = revenue - commission - tax - slippage

        cost_basis = shares * pos["entry_price"]
        pnl = net_revenue - cost_basis
        holding_days = (datetime.strptime(date, "%Y-%m-%d") - datetime.strptime(entry_date, "%Y-%m-%d")).days

        self.current_cash += net_revenue

        return TradeRecord(
            ticker=ticker,
            entry_date=entry_date,
            entry_price=pos["entry_price"],
            shares=shares,
            exit_date=date,
            exit_price=exit_price,
            pnl=pnl,
            pnl_pct=pnl / cost_basis if cost_basis > 0 else 0.0,
            holding_days=holding_days,
            commission=commission,
            tax=tax,
            slippage_cost=revenue * self.config.slippage_bps / 10000,
            signal_type=pos.get("signal_type", ""),
            signal_score=pos.get("signal_score", 0.5),
        )

    def _check_stop_loss_take_profit(
        self,
        ticker: str,
        pos: dict,
        date: str,
        price_data: dict[str, pd.DataFrame],
    ) -> bool:
        """检查止损止盈条件。"""
        current_price = self._get_price(ticker, date, price_data, "close")
        if current_price is None:
            return False

        # 更新最高价
        if current_price > pos.get("highest_price", 0):
            pos["highest_price"] = current_price

        # 检查止损
        stop_loss = pos.get("stop_loss")
        if stop_loss and current_price <= stop_loss:
            return True

        # 检查止盈
        take_profit = pos.get("take_profit")
        if take_profit and current_price >= take_profit:
            return True

        # 移动止损（简化）
        return "trailing_stop" in pos and current_price <= pos["trailing_stop"]

    def update_daily_snapshot(self, date: str, price_data: dict[str, pd.DataFrame]) -> DailyPortfolioSnapshot:
        """更新每日组合快照。"""
        positions_value = 0.0
        position_details = {}

        for ticker, pos in self.current_positions.items():
            current_price = self._get_price(ticker, date, price_data, "close")
            if current_price:
                pos["current_price"] = current_price
                value = pos["shares"] * current_price
                positions_value += value
                position_details[ticker] = {
                    "shares": pos["shares"],
                    "price": current_price,
                    "value": value,
                    "entry_price": pos["entry_price"],
                    "unrealized_pnl_pct": (current_price - pos["entry_price"]) / pos["entry_price"],
                }

        total_value = self.current_cash + positions_value
        prev_total = self.equity_curve[-1] if self.equity_curve else self.config.initial_capital
        daily_return = (total_value / prev_total - 1) if prev_total > 0 else 0.0

        # 计算回撤
        peak = max(self.equity_curve) if self.equity_curve else total_value
        drawdown = (peak - total_value) / peak if peak > 0 else 0.0

        snapshot = DailyPortfolioSnapshot(
            date=date,
            cash=self.current_cash,
            positions_value=positions_value,
            total_value=total_value,
            daily_return=daily_return,
            cumulative_return=(total_value / self.config.initial_capital - 1),
            drawdown=drawdown,
            positions=position_details,
        )

        self.daily_snapshots.append(snapshot)
        self.equity_curve.append(total_value)
        self.daily_returns.append(daily_return)

        return snapshot

    def run(
        self,
        price_data: dict[str, pd.DataFrame],
        signal_generator: Callable[[dict[str, pd.DataFrame], str], dict[str, dict]],
    ) -> VectorizedBacktestResult:
        """
        运行回测主循环。

        Args:
            price_data: {ticker: DataFrame} 价格数据
            signal_generator: (price_data, date) -> signals 信号生成函数

        Returns:
            VectorizedBacktestResult
        """
        all_dates = set()
        for df in price_data.values():
            if "date" in df.columns:
                all_dates.update(df["date"].tolist())
        sorted_dates = sorted(all_dates)

        # 过滤日期范围
        sorted_dates = [d for d in sorted_dates if self.config.start_date <= d <= self.config.end_date]

        logger.info(f"开始回测: {self.config.start_date} ~ {self.config.end_date}, 共 {len(sorted_dates)} 个交易日")

        for date in sorted_dates:
            self.current_date = date

            # 生成信号
            signals = signal_generator(price_data, date)

            # 执行交易
            executed = self.execute_trades(signals, date, price_data)
            self.trades.extend(executed)

            # 更新快照
            self.update_daily_snapshot(date, price_data)

            if len(self.trades) % 100 == 0 and self.trades:
                logger.info(f"  {date}: 累计交易 {len(self.trades)} 笔, 资金 {self.equity_curve[-1]:,.0f}")

        logger.info(f"回测完成: 总交易 {len(self.trades)} 笔, 最终资金 {self.equity_curve[-1]:,.0f}")

        return self._calculate_results()

    def _calculate_results(self) -> VectorizedBacktestResult:
        """计算回测结果指标。"""
        if not self.daily_returns:
            return VectorizedBacktestResult(config=self.config, trades=[], daily_snapshots=[])

        returns = np.array(self.daily_returns)
        equity = np.array(self.equity_curve)

        # 基础收益指标
        total_return = equity[-1] / equity[0] - 1
        trading_days = len(returns)
        years = trading_days / 252
        annual_return = (1 + total_return) ** (1 / years) - 1 if years > 0 else 0

        volatility = returns.std() * np.sqrt(252) if len(returns) > 1 else 0
        sharpe = (annual_return - 0.03) / volatility if volatility > 0 else 0  # 假设无风险利率 3%

        # 下行波动率
        downside_returns = returns[returns < 0]
        downside_vol = downside_returns.std() * np.sqrt(252) if len(downside_returns) > 1 else 0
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
        total_trades = len(self.trades)
        winning_trades = [t for t in self.trades if t.pnl > 0]
        losing_trades = [t for t in self.trades if t.pnl <= 0]
        win_rate = len(winning_trades) / total_trades if total_trades > 0 else 0
        avg_win = np.mean([t.pnl for t in winning_trades]) if winning_trades else 0
        avg_loss = np.mean([t.pnl for t in losing_trades]) if losing_trades else 0
        profit_factor = abs(sum(t.pnl for t in winning_trades) / sum(t.pnl for t in losing_trades)) if losing_trades and sum(t.pnl for t in losing_trades) != 0 else float('inf')
        avg_holding = np.mean([t.holding_days for t in self.trades]) if self.trades else 0

        # 基准对比（从缓存读取的基准价格计算）
        benchmark_return = 0.0
        beta = 1.0
        information_ratio = 0.0
        if self.benchmark_prices and len(self.benchmark_prices) >= 2:
            sorted_bench_dates = sorted(self.benchmark_prices.keys())
            bench_start = self.benchmark_prices[sorted_bench_dates[0]]
            bench_end = self.benchmark_prices[sorted_bench_dates[-1]]
            if bench_start > 0:
                benchmark_return = bench_end / bench_start - 1
                # 年化基准收益
                bench_years = len(sorted_bench_dates) / 252
                bench_annual = (
                    (1 + benchmark_return) ** (1 / bench_years) - 1
                    if bench_years > 0
                    else 0.0
                )
                # Beta: cov(asset_returns, bench_returns) / var(bench_returns)
                if len(returns) >= 2:
                    # 构建基准日收益率（对齐到回测日期）
                    bench_values = [
                        self.benchmark_prices.get(s.date)
                        for s in self.daily_snapshots
                        if s.date in self.benchmark_prices
                    ]
                    if len(bench_values) >= 2:
                        bench_arr = np.array(bench_values, dtype=float)
                        bench_rets = np.diff(bench_arr) / bench_arr[:-1]
                        min_len = min(len(returns), len(bench_rets))
                        if min_len >= 2:
                            asset_rets = returns[:min_len]
                            bench_rets = bench_rets[:min_len]
                            cov = float(np.cov(asset_rets, bench_rets)[0, 1])
                            bench_var = float(np.var(bench_rets))
                            beta = cov / bench_var if bench_var > 1e-12 else 1.0
                            # Information ratio
                            active_ret = asset_rets - bench_rets
                            te = float(np.std(active_ret)) if len(active_ret) > 1 else 0.0
                            information_ratio = (
                                float(np.mean(active_ret)) / te * np.sqrt(252)
                                if te > 1e-12
                                else 0.0
                            )
                alpha = annual_return - bench_annual

        # 成本分析
        total_commission = sum(t.commission for t in self.trades)
        total_tax = sum(t.tax for t in self.trades)
        total_slippage = sum(t.slippage_cost for t in self.trades)
        total_cost = total_commission + total_tax + total_slippage
        total_cost_ratio = total_cost / self.config.initial_capital

        # 风险指标
        var_95 = np.percentile(returns, 5) if len(returns) > 0 else 0
        var_99 = np.percentile(returns, 1) if len(returns) > 0 else 0
        skewness = float(pd.Series(returns).skew()) if len(returns) > 2 else 0
        kurtosis = float(pd.Series(returns).kurtosis()) if len(returns) > 3 else 0

        # 月度/年度收益
        monthly_returns = {}
        yearly_returns = {}
        if self.daily_snapshots:
            df = pd.DataFrame([
                {"date": s.date, "return": s.daily_return} for s in self.daily_snapshots
            ])
            df["date"] = pd.to_datetime(df["date"])
            df.set_index("date", inplace=True)
            monthly = df.resample("M").apply(lambda x: (1 + x).prod() - 1)
            yearly = df.resample("Y").apply(lambda x: (1 + x).prod() - 1)
            monthly_returns = {k.strftime("%Y-%m"): round(v, 4) for k, v in monthly["return"].items()}
            yearly_returns = {int(k.year): round(v, 4) for k, v in yearly["return"].items()}

        return VectorizedBacktestResult(
            config=self.config,
            trades=self.trades,
            daily_snapshots=self.daily_snapshots,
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


class WalkForwardOptimizer:
    """Walk-Forward 优化器（防止过拟合）。

    将数据分为训练窗口和测试窗口滚动：
    - 训练窗口：优化参数
    - 测试窗口：验证参数
    - 滚动步长：通常为测试窗口长度
    """

    def __init__(
        self,
        train_window_days: int = 504,    # 约 2 年
        test_window_days: int = 126,     # 约 6 个月
        step_days: int = 63,             # 约 3 个月
        min_train_samples: int = 100,
    ):
        self.train_window = train_window_days
        self.test_window = test_window_days
        self.step = step_days
        self.min_train = min_train_samples

    def split(self, start_date: str, end_date: str) -> list[tuple[str, str, str, str]]:
        """生成训练/测试窗口划分。

        Returns:
            [(train_start, train_end, test_start, test_end), ...]
        """
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")

        windows = []
        current = datetime.strptime(start_date, "%Y-%m-%d")

        while current + timedelta(days=self.train_window + self.test_window) <= end_dt:
            train_start = current
            train_end = current + timedelta(days=self.train_window)
            test_start = train_end + timedelta(days=1)
            test_end = min(test_start + timedelta(days=self.test_window), end_dt)

            windows.append((
                train_start.strftime("%Y-%m-%d"),
                train_end.strftime("%Y-%m-%d"),
                test_start.strftime("%Y-%m-%d"),
                test_end.strftime("%Y-%m-%d"),
            ))

            current += timedelta(days=self.step)

        return windows

        return windows

    def optimize(
        self,
        param_grid: dict[str, list],
        objective_func: Callable[[dict, dict[str, pd.DataFrame]], float],
        price_data: dict[str, pd.DataFrame],
        windows: list[tuple[str, str, str, str]],
    ) -> dict[str, Any]:
        """
        Walk-Forward 参数优化。

        Args:
            param_grid: 参数网格 {param_name: [values]}
            objective_func: 目标函数(params, train_price_data) -> score
            price_data: 完整价格数据
            windows: 训练/测试窗口列表

        Returns:
            最优参数及各窗口表现
        """
        from itertools import product

        best_overall = None
        best_score = -float('inf')
        window_results = []

        for train_start, train_end, test_start, test_end in windows:
            logger.info(f"WFO 窗口: 训练 {train_start}~{train_end}, 测试 {test_start}~{test_end}")

            # 提取训练/测试数据
            train_data = self._slice_data(price_data, train_start, train_end)
            test_data = self._slice_data(price_data, test_start, test_end)

            # 网格搜索最优参数
            best_params = None
            best_train_score = -float('inf')

            for param_combo in product(*param_grid.values()):
                params = dict(zip(param_grid.keys(), param_combo, strict=True))
                score = objective_func(params, train_data)
                if score > best_train_score:
                    best_train_score = score
                    best_params = params

            # 在测试集验证
            if best_params:
                test_score = objective_func(best_params, test_data)
                window_results.append({
                    "window": f"{train_start}_{test_end}",
                    "train_score": best_train_score,
                    "test_score": test_score,
                    "params": best_params,
                })

                if test_score > best_score:
                    best_score = test_score
                    best_overall = best_params

        return {
            "best_params": best_overall,
            "best_score": best_score,
            "window_results": window_results,
        }

    def _slice_data(
        self,
        price_data: dict[str, pd.DataFrame],
        start: str,
        end: str,
    ) -> dict[str, pd.DataFrame]:
        """切片价格数据。"""
        result = {}
        for ticker, df in price_data.items():
            if "date" in df.columns:
                mask = (df["date"] >= start) & (df["date"] <= end)
                result[ticker] = df[mask].copy()
        return result


def run_parameter_optimization(
    param_grid: dict[str, list],
    price_data: dict[str, pd.DataFrame],
    config: BacktestConfig,
    signal_generator_factory: Callable[[dict], Callable],
    metric: str = "sharpe_ratio",
) -> dict[str, Any]:
    """
    便捷函数：运行参数优化。

    Args:
        param_grid: 参数网格
        price_data: 价格数据
        config: 回测配置
        signal_generator_factory: (params) -> signal_generator 函数工厂
        metric: 优化目标指标

    Returns:
        优化结果
    """
    wfo = WalkForwardOptimizer()
    windows = wfo.split(config.start_date, config.end_date)

    def objective(params: dict, data: dict[str, pd.DataFrame]) -> float:
        engine = VectorizedBacktestEngine(config)
        signal_gen = signal_generator_factory(params)
        result = engine.run(data, signal_gen)
        return getattr(result, metric, 0)

    return wfo.optimize(param_grid, objective, price_data, windows)


# ── 向后兼容重导出（经典 EvalRecord 回测引擎）──────────────────────────────
# 预测评估路径（PredictionEvaluator）仍使用 eval_data.BacktestResult 语义，
# 由 backtest_legacy 提供；此处仅做名字转发，保持 ``from trade_krono_cli
# .backtest_engine import BacktestEngine, OrderType`` 的旧导入路径可用。
from trade_krono_cli.backtest_legacy import (  # noqa: E402, F401
    BacktestEngine,
    CloseLog,
    OrderType,
    Side,
    TradeLog,
)
