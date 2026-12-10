"""scripts.universe — 全市场统一前置股票池过滤（拆分后的子模块）。

对外保持与旧版 ``scripts.universe_filter`` 兼容的公共 API：
- 数据模型：UniverseRules、TickerMetrics
- K 线指标：compute_kline_metrics、_read_kline_metrics、_stale_days
- 硬门槛/分行业筛选：evaluate_ticker、_classify_industry_camp
- 财务/估值抓取：_fetch_quotes、_financial_workers、_fetch_one_financial、_fetch_financial_metrics
- 快照构建/读写/过滤：build_universe、save_universe、load_universe、apply_universe_filter、
  consume_universe、load_universe_tickers、resolve_universe_file、universe_path
- 统计标签：REASON_LABELS
- CLI：parse_args、main

子模块职责划分：
- universe.constants   共享常量与阈值
- universe.models      UniverseRules / TickerMetrics 数据模型
- universe.kline       K 线指标计算
- universe.screen      硬门槛与分行业财务筛选
- universe.financial   财务与估值指标获取（akshare/腾讯/缓存）
- universe.snapshot    快照构建、读写、交集过滤
- universe.cli         命令行入口
"""

from __future__ import annotations

from .cli import main, parse_args
from .constants import (
    CYCLE_INDUSTRY_KEYWORDS,
    DEFAULT_MIN_MARKET_CAP_YI,
    MAX_STALE_CALENDAR_DAYS,
    MIN_AVG_AMOUNT_20D,
    MIN_LISTING_BARS,
    MIN_LISTING_DAYS,
    MIN_PRICE,
    REASON_LABELS,
    STABLE_INDUSTRY_KEYWORDS,
    UNIVERSE_FILE_ENV,
    UNIVERSE_FILE_PREFIX,
    UNIVERSE_MAX_AGE_DAYS,
)
from .financial import (
    _fetch_financial_metrics,
    _fetch_one_financial,
    _fetch_quotes,
    _financial_workers,
    _safe_float,
)
from .kline import _normalize_kline, _read_kline_metrics, _stale_days, compute_kline_metrics
from .models import TickerMetrics, UniverseRules
from .screen import _classify_industry_camp, evaluate_ticker
from .snapshot import (
    apply_universe_filter,
    build_universe,
    consume_universe,
    load_universe,
    load_universe_tickers,
    resolve_universe_file,
    save_universe,
    universe_path,
)

__all__ = [
    "UniverseRules",
    "TickerMetrics",
    "REASON_LABELS",
    "DEFAULT_MIN_MARKET_CAP_YI",
    "MIN_LISTING_DAYS",
    "MIN_LISTING_BARS",
    "MAX_STALE_CALENDAR_DAYS",
    "MIN_PRICE",
    "MIN_AVG_AMOUNT_20D",
    "UNIVERSE_FILE_PREFIX",
    "UNIVERSE_FILE_ENV",
    "UNIVERSE_MAX_AGE_DAYS",
    "STABLE_INDUSTRY_KEYWORDS",
    "CYCLE_INDUSTRY_KEYWORDS",
    "compute_kline_metrics",
    "_read_kline_metrics",
    "_stale_days",
    "_normalize_kline",
    "evaluate_ticker",
    "_classify_industry_camp",
    "_fetch_quotes",
    "_financial_workers",
    "_fetch_one_financial",
    "_fetch_financial_metrics",
    "_safe_float",
    "build_universe",
    "save_universe",
    "load_universe",
    "apply_universe_filter",
    "consume_universe",
    "load_universe_tickers",
    "resolve_universe_file",
    "universe_path",
    "parse_args",
    "main",
]
