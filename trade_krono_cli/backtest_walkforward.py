"""trade_krono_cli.backtest_walkforward — Walk-Forward 参数优化。

从 backtest_engine.py 拆分，专门负责：
  · WalkForwardOptimizer：训练/测试窗口划分与滚动优化
  · run_parameter_optimization：便捷函数，运行参数网格搜索
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    import pandas as pd

    from trade_krono_cli.backtest_models import BacktestConfig, VectorizedBacktestResult

from loguru import logger

from trade_krono_cli.backtest_engine import VectorizedBacktestEngine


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
        result: dict[str, pd.DataFrame] = {}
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

    def objective(params: dict, data: dict[str, object]) -> float:
        engine = VectorizedBacktestEngine(config)
        signal_gen = signal_generator_factory(params)
        result: VectorizedBacktestResult = engine.run(data, signal_gen)  # type: ignore[arg-type]
        return getattr(result, metric, 0)

    return wfo.optimize(param_grid, objective, price_data, windows)
