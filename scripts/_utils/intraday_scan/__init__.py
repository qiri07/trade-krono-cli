"""scripts._utils.intraday_scan — 盘中技术信号扫描器（包）。

核心逻辑已从 scripts/intraday_scan.py 拆分为焦点子模块：
  - constants  — 周期、信号、交易时间等常量定义
  - models     — IntradayResult 结果数据结构
  - indicators — MA / MACD DIF / 金叉 / 多头等纯计算指标
  - fetch      — akshare 代码符号转换
  - whitelist  — 静态 + 巴菲特动态白名单构造与 ticker 归一化
  - schedule   — 交易日/交易时段判断与参考 K 线索引
  - output     — Rich 表格、飞书卡片、JSON 落盘

scripts/intraday_scan.py 保留 CLI 入口（argparse + main）以及需与测试
monkeypatch 目标保持一致的模块级名称绑定（_fetch_minute_bars / _check_resonance /
_get_price / _scan_one / scan），保持 `uv run python scripts/intraday_scan.py`
的调用方式不变。
"""

from __future__ import annotations

from .constants import (  # noqa: F401
    _FETCH_PERIODS,
    _MODE_TO_SIGNALS,
    _REF_IDX,
    _SIGNAL_LABELS,
    _TRADING_END,
    _TRADING_START,
    PRIMARY_PERIOD,
    RESONANCE_PERIODS,
    SIG_GOLDEN_CROSS,
    SIG_MACD_RISING,
    SIG_MULTI_HEAD,
    SIG_RESONANCE,
)
from .fetch import _ticker_to_akshare_symbol  # noqa: F401
from .indicators import (  # noqa: F401
    _calc_ma,
    _calc_macd_dif,
    _check_golden_cross,
    _check_macd_rising,
    _check_multi_head,
    _coerce_floats,
)
from .models import IntradayResult  # noqa: F401
from .output import (  # noqa: F401
    _build_feishu_card,
    _build_rich_table,
    _save_json,
)
from .schedule import (  # noqa: F401
    get_ref_idx,
    is_trading_day,
    is_trading_hours,
)
from .whitelist import _load_whitelist, _normalize_tickers  # noqa: F401

__all__ = [
    "PRIMARY_PERIOD",
    "_FETCH_PERIODS",
    "RESONANCE_PERIODS",
    "_REF_IDX",
    "_TRADING_START",
    "_TRADING_END",
    "SIG_GOLDEN_CROSS",
    "SIG_MULTI_HEAD",
    "SIG_MACD_RISING",
    "SIG_RESONANCE",
    "_SIGNAL_LABELS",
    "_MODE_TO_SIGNALS",
    "_coerce_floats",
    "_calc_ma",
    "_calc_macd_dif",
    "_check_golden_cross",
    "_check_multi_head",
    "_check_macd_rising",
    "_ticker_to_akshare_symbol",
    "IntradayResult",
    "_build_feishu_card",
    "_build_rich_table",
    "_save_json",
    "get_ref_idx",
    "is_trading_day",
    "is_trading_hours",
    "_load_whitelist",
    "_normalize_tickers",
]
