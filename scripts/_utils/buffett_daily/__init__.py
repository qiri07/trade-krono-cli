"""scripts._utils.buffett_daily — 巴菲特六闸门筛选 + 逐只技术分析与飞书推送（纯逻辑层）。

子模块：
  - whitelist：动态白名单读写（_DYNAMIC_WHITELIST_NAME、_write_dynamic_whitelist、_write_dynamic_whitelist_from_codes）
  - parsing：结果文件解析与 ticker 标准化（_ticker_to_code、_normalize_ticker、_parse_passing_stocks、_parse_total_screened）
  - screening：完整并行筛选流程（_run_full_screen）
  - push：飞书推送（_push_stock_analysis、_push_final_summary）
  - runner：主流程编排（run）

CLI 入口与 `main()` 保留于 scripts/buffett_daily.py 薄 shim。
"""

from __future__ import annotations

from .parsing import (  # noqa: F401
    _normalize_ticker,
    _parse_passing_stocks,
    _parse_total_screened,
    _ticker_to_code,
)
from .push import (  # noqa: F401
    _push_final_summary,
    _push_stock_analysis,
)
from .runner import run  # noqa: F401
from .screening import _run_full_screen  # noqa: F401
from .whitelist import (  # noqa: F401
    _DYNAMIC_WHITELIST_NAME,
    _write_dynamic_whitelist,
    _write_dynamic_whitelist_from_codes,
)

__all__ = [
    "_DYNAMIC_WHITELIST_NAME",
    "_normalize_ticker",
    "_parse_passing_stocks",
    "_parse_total_screened",
    "_push_final_summary",
    "_push_stock_analysis",
    "_run_full_screen",
    "_ticker_to_code",
    "_write_dynamic_whitelist",
    "_write_dynamic_whitelist_from_codes",
    "run",
]
