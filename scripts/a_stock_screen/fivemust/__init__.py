"""scripts.a_stock_screen.fivemust — A股「五必」筛选器（包）。

融合五大量化条件（历史低位 / 底部扎实 / 业绩优秀 / 筹码集中 / 日K多头突破），
提供可复用的纯计算函数，供 scripts/a_stock_screen/cli.py 及
combined_stock_analysis 交集汇总调用。

子模块划分：
  constants   — FIVEMUST_RULES / BUFFETT_CACHE_DB 量化阈值常量
  models      — FiveMustResult 数据模型
  kline       — K 线读取与复权清洗（_load_kline_to_date / _thscode / _load_share_cap）
  conditions  — 五个筛选条件的独立判定（_eval_cond1~5, _compute_turnover_and_cap）
  financial   — buffett_cache 财务数据读取（_load_financial_cfo / _parse_yq / _safe_float）
  holder      — akshare 股东户数接口补漏（_fetch_holder_concentration）
  orchestrator — screen_five_must 总编排

保持与原单模块 scripts/a_stock_screen/fivemust.py 完全一致的公开 API。
"""

from __future__ import annotations

from .conditions import (
    _compute_turnover_and_cap,
    _eval_cond1_history_low,
    _eval_cond2_bottom_solid,
    _eval_cond3_performance,
    _eval_cond4_concentration,
    _eval_cond4_concentration_from_holder,
    _eval_cond5_breakout,
)
from .constants import BUFFETT_CACHE_DB, FIVEMUST_RULES
from .financial import _load_financial_cfo, _parse_yq, _safe_float
from .holder import _fetch_holder_concentration
from .kline import _load_kline_to_date, _load_share_cap, _thscode
from .models import FiveMustResult
from .orchestrator import screen_five_must

__all__ = [
    "BUFFETT_CACHE_DB",
    "FIVEMUST_RULES",
    "FiveMustResult",
    "_compute_turnover_and_cap",
    "_eval_cond1_history_low",
    "_eval_cond2_bottom_solid",
    "_eval_cond3_performance",
    "_eval_cond4_concentration",
    "_eval_cond4_concentration_from_holder",
    "_eval_cond5_breakout",
    "_fetch_holder_concentration",
    "_load_financial_cfo",
    "_load_kline_to_date",
    "_load_share_cap",
    "_parse_yq",
    "_safe_float",
    "_thscode",
    "screen_five_must",
]
