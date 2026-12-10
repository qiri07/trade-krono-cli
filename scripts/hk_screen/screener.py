#!/usr/bin/env python3
"""scripts/hk_screen/screener.py — 港股筛选器（向后兼容薄 shim）。

实际实现已拆分至 scripts/_utils/hk_screen/screener/ 包；
本文件仅保留模块级名称绑定，以保持
`from scripts.hk_screen.screener import ...` 与测试 monkeypatch 契约。
"""

from __future__ import annotations

from loguru import logger  # noqa: F401 (重导出，供测试 monkeypatch)

from scripts._utils.hk_screen.screener import (  # noqa: F401
    HKScreenResult,
    RuleVerdict,
    compute_quality_score,
    count_passed_rules,
    fmt_cap,
    fmt_pe,
    fmt_roe,
    normalize_dividend_yield,
    print_screen_summary,
    screen_hk_stocks,
)

__all__ = [
    "HKScreenResult",
    "RuleVerdict",
    "compute_quality_score",
    "count_passed_rules",
    "normalize_dividend_yield",
    "print_screen_summary",
    "screen_hk_stocks",
    "fmt_pe",
    "fmt_roe",
    "fmt_cap",
    "logger",
]
