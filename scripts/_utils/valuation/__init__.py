"""scripts._utils.valuation — 估值评估与建议买入价分析（纯逻辑层）。

子模块：
  - models：ValuationResult 数据类
  - calculators：_safe_float、calc_graham_price、calc_pe_median_price、calc_ddm_price、calc_valuation_score
  - evaluator：evaluate_valuation、_build_valuation_conclusion、_build_valuation_notes
  - batch：batch_evaluate

CLI 入口与需被测试导入的模块级名称绑定保留于 scripts/valuation.py 薄 shim。
"""

from __future__ import annotations

from .batch import batch_evaluate  # noqa: F401
from .calculators import (  # noqa: F401
    _CYCLIC_KEYWORDS,
    _FINANCIAL_KEYWORDS,
    _is_cyclic,
    _is_financial,
    _safe_float,
    calc_ddm_price,
    calc_graham_price,
    calc_pe_median_price,
    calc_valuation_score,
)
from .evaluator import (  # noqa: F401
    _build_valuation_conclusion,
    _build_valuation_notes,
    evaluate_valuation,
)
from .models import ValuationResult  # noqa: F401

__all__ = [
    "ValuationResult",
    "_build_valuation_conclusion",
    "_build_valuation_notes",
    "_CYCLIC_KEYWORDS",
    "_FINANCIAL_KEYWORDS",
    "_is_cyclic",
    "_is_financial",
    "_safe_float",
    "batch_evaluate",
    "calc_ddm_price",
    "calc_graham_price",
    "calc_pe_median_price",
    "calc_valuation_score",
    "evaluate_valuation",
]
