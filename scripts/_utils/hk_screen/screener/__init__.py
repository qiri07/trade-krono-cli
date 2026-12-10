"""scripts._utils.hk_screen.screener — 港股筛选器核心逻辑（包）。

从 scripts/hk_screen/screener.py 拆分：
  - models：数据模型（HKScreenResult, RuleVerdict）
  - rules：规则逐条判定（count_passed_rules）
  - screen：批量筛选/质量分/格式化/摘要（screen_hk_stocks, compute_quality_score, ...）

shim 脚本 scripts/hk_screen/screener.py 仅保留模块级名称绑定，
以保持 `from scripts.hk_screen.screener import ...` 与测试 monkeypatch 契约。
"""

from __future__ import annotations

from .models import HKScreenResult, RuleVerdict  # noqa: F401
from .rules import count_passed_rules  # noqa: F401
from .screen import (  # noqa: F401
    compute_quality_score,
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
    "count_passed_rules",
    "normalize_dividend_yield",
    "compute_quality_score",
    "fmt_pe",
    "fmt_roe",
    "fmt_cap",
    "screen_hk_stocks",
    "print_screen_summary",
]
