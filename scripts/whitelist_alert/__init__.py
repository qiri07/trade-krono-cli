"""白名单异常监控与告警（兼容 shim）。

原 `scripts/whitelist_alert.py` 已拆分为本包下的子模块，本模块保留
`scripts.whitelist_alert` 的导入路径，所有公开名称均由子模块重新导出，
供 tests/test_whitelist_alert.py 与 scripts/flow_steps.py 等现有调用方继续使用。
"""

from __future__ import annotations

from . import (  # noqa: F401
    cashflow,
    cli,
    financial,
    industry,
    kline,
    liquidity,
    models,
    orchestrator,
    push,
    report,
    st,
    state,
    ticker,
)
from .cashflow import _check_cash_flow  # noqa: F401
from .cli import main  # noqa: F401
from .constants import (  # noqa: F401
    _CST,
    _FINANCIAL_NAME_KEYWORDS,
    _FUYAO_BASE,
    _FUYAO_HEADERS,
    _KNOWN_FINANCIAL_TICKERS,
    CASH_FLOW_MIN_YI,
    DEBT_TO_ASSET_MAX,
    FINANCIAL_INDUSTRY_PREFIXES,
    LIMIT_DOWN_PCT,
    LIMIT_UP_PCT,
    MAX_STALE_CALENDAR_DAYS,
    MIN_AVG_AMOUNT_20D_YI,
    MIN_MARKET_CAP_YI,
    PB_MAX,
    PE_MAX,
    PE_MIN,
    STATE_FILE,
    SUSPENSION_MAX_DAYS_30D,
)
from .financial import _check_pe, _load_financial, _safe_float  # noqa: F401
from .industry import (  # noqa: F401
    _get_industry_code,
    _industry_cache,
    _industry_lock,
    _is_financial_by_fallback,
    _is_financial_industry,
    _write_industry_to_cache,
)
from .kline import _check_price_and_kline  # noqa: F401
from .liquidity import _check_liquidity_and_market_cap  # noqa: F401
from .models import StockAlert  # noqa: F401
from .orchestrator import analyze_whitelist  # noqa: F401
from .push import push_alerts  # noqa: F401
from .report import build_report  # noqa: F401
from .st import _is_st  # noqa: F401
from .state import _diff_state, _load_previous_state, _now_str, _save_state  # noqa: F401
from .ticker import _get_name, _normalize_ticker, _to_thscode  # noqa: F401

__all__ = [
    "StockAlert",
    "analyze_whitelist",
    "build_report",
    "push_alerts",
    "_check_cash_flow",
    "_check_pe",
    "_check_price_and_kline",
    "_diff_state",
    "_get_industry_code",
    "_get_name",
    "_is_financial_by_fallback",
    "_is_financial_industry",
    "_is_st",
    "_load_financial",
    "_load_previous_state",
    "_normalize_ticker",
    "_now_str",
    "_save_state",
    "_safe_float",
    "_to_thscode",
    "_write_industry_to_cache",
    "main",
    # constants
    "CASH_FLOW_MIN_YI",
    "DEBT_TO_ASSET_MAX",
    "FINANCIAL_INDUSTRY_PREFIXES",
    "LIMIT_DOWN_PCT",
    "LIMIT_UP_PCT",
    "MAX_STALE_CALENDAR_DAYS",
    "MIN_AVG_AMOUNT_20D_YI",
    "MIN_MARKET_CAP_YI",
    "PB_MAX",
    "PE_MAX",
    "PE_MIN",
    "SUSPENSION_MAX_DAYS_30D",
    "STATE_FILE",
]
