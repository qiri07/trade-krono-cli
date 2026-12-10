"""scripts.a_stock_screen.fivemust.constants — 五必筛选量化阈值常量。"""

from __future__ import annotations

from pathlib import Path

# 五必量化阈值（可按需调整）
FIVEMUST_RULES = {
    # 条件 1：3 年价格分位数上限（≤30% 视为历史低位）
    "price_percentile_max": 0.30,
    # 看回窗口（交易日）：3 年 ≈ 750 个交易日
    "lookback_trading_days": 750,
    # 条件 2：底部扎实——近 20 日波动率上限（最高/最低-1）
    "max_20d_volatility": 0.25,
    # 最近 5 日累计涨幅上限
    "max_5d_return": 0.20,
    # 条件 3：业绩优秀——ROE / 扣非 ROE 下限（%）
    "min_roe": 10.0,
    "min_roe_excl": 10.0,
    # 条件 5：均线周期
    "ma_fast": 5,
    "ma_mid": 10,
    "ma13": 13,
    "ma_slow": 20,
    "ma_trend": 60,
    # 突破判定窗口（交易日）
    "breakout_window": 20,
    # 条件 4：筹码集中——20日日均换手率上限（越低越集中）
    "max_turnover_rate_20d": 0.015,
}

# buffett_cache.db 持久化路径（财务数据、股票名称映射）
BUFFETT_CACHE_DB = Path("outputs/cache/buffett_cache.db")
