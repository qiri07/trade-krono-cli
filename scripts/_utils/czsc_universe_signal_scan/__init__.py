"""scripts._utils.czsc_universe_signal_scan — 全市场 CZSC 缠论信号扫描（纯逻辑层）。

子模块：
  - constants：项目路径、信号配置、常量
  - convert：DB → parquet 增量转换
  - signals：信号计算 worker、ST 过滤、单预设筛选、覆盖度校验
  - report：命中详情读取、信号格式化、飞书内容构建
  - runner：主流程编排（convert / scan / coverage / push）

CLI 入口 main() 保留于 scripts/czsc_universe_signal_scan.py 薄 shim。
"""

from __future__ import annotations

from .constants import (  # noqa: F401
    CONDITION,
    CONDITION_THIRD_BUY,
    LOG_DIR,
    MIN_BARS,
    OUT_DIR,
    SIGNALS_CONFIG,
    SIGNALS_CONFIG_THIRD_BUY,
    VALID_PREFIXES,
    WORKERS,
)
from .convert import (  # noqa: F401
    db_to_parquet_incremental,
    ensure_dirs,
    get_db_latest_date,
    get_latest_bar_date,
)
from .report import (  # noqa: F401
    _build_czsc_feishu_content,
    _format_matched_signals,
    _read_hit_details,
)
from .runner import run  # noqa: F401
from .signals import (  # noqa: F401
    _exclude_st_tickers,
    daily_coverage,
    run_screen,
    screen_one,
    signal_key,
)

__all__ = [
    "CONDITION",
    "CONDITION_THIRD_BUY",
    "LOG_DIR",
    "MIN_BARS",
    "OUT_DIR",
    "SIGNALS_CONFIG",
    "SIGNALS_CONFIG_THIRD_BUY",
    "VALID_PREFIXES",
    "WORKERS",
    "db_to_parquet_incremental",
    "get_db_latest_date",
    "get_latest_bar_date",
    "ensure_dirs",
    "_build_czsc_feishu_content",
    "_format_matched_signals",
    "_read_hit_details",
    "run",
    "_exclude_st_tickers",
    "daily_coverage",
    "run_screen",
    "screen_one",
    "signal_key",
]
