"""trade_krono_cli.backtest_models — 回测数据模型与常量。

从 backtest_engine.py 拆分，专门负责：
  · 回测配置 BacktestConfig
  · 交易记录 TradeRecord
  · 每日组合快照 DailyPortfolioSnapshot
  · 向量化回测结果 VectorizedBacktestResult
  · 回测常量（技术面阈值、ATR、止损止盈、统计等）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ── 常量定义 ────────────────────────────────────────────────────────────────────
# 技术面评分阈值
TECH_SCORE_BUY_THRESHOLD: float = 0.6
TECH_SCORE_SELL_THRESHOLD: float = 0.4
# 综合得分权重
TECH_SCORE_WEIGHT: float = 0.7
RESONANCE_SCORE_WEIGHT: float = 0.3
# ATR 计算窗口
ATR_WINDOW: int = 14
# 止损止盈倍数
STOP_LOSS_ATR_MULTIPLIER: float = 2.0
TAKE_PROFIT_ATR_MULTIPLIER: float = 3.0
# 价格比较容差
PRICE_EPSILON: float = 1e-12
# 最小数据点数（用于统计计算）
MIN_DATA_POINTS: int = 2
# 交易日年化天数
TRADING_DAYS_PER_YEAR: int = 252
# 偏度计算最小样本数
SKEWNESS_MIN_SAMPLES: int = 3
# 峰度计算最小样本数
KURTOSIS_MIN_SAMPLES: int = 4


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
