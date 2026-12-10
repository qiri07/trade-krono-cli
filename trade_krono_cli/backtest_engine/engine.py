"""trade_krono_cli.backtest_engine.engine — 向量化回测引擎核心类。

从 backtest_engine.py 拆分，保留 ``VectorizedBacktestEngine`` 核心类；
数据模型与常量位于 :mod:`trade_krono_cli.backtest_models`，
Walk-Forward 优化位于 :mod:`trade_krono_cli.backtest_walkforward`。

具体职责已拆分到子模块：
  - signals：每日交易信号计算
  - positions：持仓开仓/平仓与成本计算
  - execution：交易执行（买卖/止损/止盈）
  - stops：价格查找与止损止盈判断
  - snapshot：每日组合快照
  - results：绩效指标计算
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    import pandas as pd

    from trade_krono_cli.backtest_models import (
        BacktestConfig,
        DailyPortfolioSnapshot,
        TradeRecord,
        VectorizedBacktestResult,
    )

from loguru import logger

from trade_krono_cli.backtest_engine.execution import execute_trades
from trade_krono_cli.backtest_engine.results import calculate_results
from trade_krono_cli.backtest_engine.signals import calculate_signals
from trade_krono_cli.backtest_engine.snapshot import update_daily_snapshot
from trade_krono_cli.market_state import MarketState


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
        self.current_positions: dict[str, dict] = {}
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
            self.benchmark_prices = dict(
                zip(
                    df["timestamps"].dt.strftime("%Y-%m-%d"),
                    df["close"],
                    strict=True,
                )
            )
        return df

    def calculate_signals(
        self,
        price_data: dict[str, pd.DataFrame],
        date: str,
        market_state: MarketState | str = MarketState.SIDEWAYS,
    ) -> dict:
        """计算当日所有标的的交易信号（委托给 signals 子模块）。"""
        return calculate_signals(price_data, date, market_state)

    def calculate_position_size(
        self,
        ticker: str,
        signal: dict,
        portfolio_value: float,
    ) -> int:
        """计算建议买入股数（委托给 positions 子模块）。"""
        from trade_krono_cli.backtest_engine.positions import (
            calculate_position_size_for_signal,
        )

        return calculate_position_size_for_signal(ticker, signal, portfolio_value)

    def execute_trades(
        self,
        signals: dict,
        date: str,
        price_data: dict[str, pd.DataFrame],
    ) -> list[TradeRecord]:
        """执行当日交易（买入/卖出，委托给 execution 子模块）。"""
        return execute_trades(self, signals, date, price_data)

    def _get_price(
        self,
        ticker: str,
        date: str,
        price_data: dict[str, pd.DataFrame],
        field: str = "close",
    ):
        """获取某日某字段价格（委托给 stops 子模块）。"""
        from trade_krono_cli.backtest_engine.stops import get_price

        return get_price(ticker, date, price_data, field)

    def _check_stop_loss_take_profit(
        self,
        ticker: str,
        pos: dict,
        date: str,
        price_data: dict[str, pd.DataFrame],
    ) -> bool:
        """检查止损止盈条件（委托给 stops 子模块）。"""
        from trade_krono_cli.backtest_engine.stops import check_stop_loss_take_profit

        return check_stop_loss_take_profit(ticker, pos, date, price_data)

    def update_daily_snapshot(
        self, date: str, price_data: dict[str, pd.DataFrame]
    ) -> DailyPortfolioSnapshot:
        """更新每日组合快照（委托给 snapshot 子模块）。"""
        return update_daily_snapshot(self, date, price_data)

    def run(
        self,
        price_data: dict[str, pd.DataFrame],
        signal_generator: Callable[[dict[str, pd.DataFrame], str], dict],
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

        logger.info(
            f"开始回测: {self.config.start_date} ~ {self.config.end_date}, 共 {len(sorted_dates)} 个交易日"
        )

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
                logger.info(
                    f"  {date}: 累计交易 {len(self.trades)} 笔, 资金 {self.equity_curve[-1]:,.0f}"
                )

        logger.info(
            f"回测完成: 总交易 {len(self.trades)} 笔, 最终资金 {self.equity_curve[-1]:,.0f}"
        )

        return calculate_results(self)


__all__ = [
    "VectorizedBacktestEngine",
]
