#!/usr/bin/env python3
"""scripts.universe_filter — 全市场统一前置股票池过滤（兼容 shim）。

此模块现为 `scripts.universe` 子包的兼容重导出层，保持与历史版本
完全一致的公共 API，以便现有选股脚本与测试无需改动即可继续使用。

真实实现已拆分至 `scripts/universe/` 聚焦子模块：
- universe.constants   共享常量与阈值
- universe.models      UniverseRules / TickerMetrics 数据模型
- universe.kline       K 线指标计算
- universe.screen      硬门槛与分行业财务筛选
- universe.financial   财务与估值指标获取（akshare/腾讯/缓存）
- universe.snapshot    快照构建、读写、交集过滤
- universe.cli         命令行入口
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.universe import (  # noqa: E402  (sys.path 须在 scripts 包导入前就绪)  # noqa: E402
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
    TickerMetrics,
    UniverseRules,
    _classify_industry_camp,
    _fetch_financial_metrics,
    _fetch_one_financial,
    _fetch_quotes,
    _financial_workers,
    _normalize_kline,
    _read_kline_metrics,
    _safe_float,
    _stale_days,
    apply_universe_filter,
    build_universe,
    compute_kline_metrics,
    consume_universe,
    evaluate_ticker,
    load_universe,
    load_universe_tickers,
    main,
    parse_args,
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


if __name__ == "__main__":
    main()
