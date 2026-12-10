"""scripts._utils.hk_screen.data_fetcher — 港股数据获取（纯逻辑包）。

子模块职责：
  - models        — HKRawData、TRADING_DAYS_PER_YEAR
  - indicators    — 技术/流动性指标计算
  - fetch         — 股票列表 / K 线 / 元数据加载
  - snapshot      — 实时快照兜底

CLI 入口与编排逻辑保留在 ``scripts.hk_screen.data_fetcher`` shim 中；本包只提供
纯逻辑。所有公开名称与私有 monkeypatch 绑定名均在此重新导出。
"""

from __future__ import annotations

from .fetch import (  # noqa: F401
    get_hk_connect_stocks,
    get_hk_stock_list_from_akshare,
    get_hk_stock_list_from_cache,
    load_hk_kline_from_cache,
    load_hk_metadata,
)
from .indicators import (  # noqa: F401
    compute_technical_indicators,
    listing_days_from,
    safe_float,
)
from .models import (  # noqa: F401
    TRADING_DAYS_PER_YEAR,
    HKRawData,
)
from .snapshot import fetch_hk_spot_map  # noqa: F401

# 私有 monkeypatch 绑定名（向子模块委托，保持对 scripts.hk_screen.data_fetcher shim
# 与 tests 的兼容契约）
_compute_technical_indicators = compute_technical_indicators  # noqa: F841
_fetch_hk_spot_map = fetch_hk_spot_map  # noqa: F841
_listing_days_from = listing_days_from  # noqa: F841
_load_hk_kline_from_cache = load_hk_kline_from_cache  # noqa: F841
_safe_float = safe_float  # noqa: F841

__all__ = [
    "HKRawData",
    "TRADING_DAYS_PER_YEAR",
    "compute_technical_indicators",
    "fetch_hk_spot_map",
    "get_hk_connect_stocks",
    "get_hk_stock_list_from_akshare",
    "get_hk_stock_list_from_cache",
    "listing_days_from",
    "load_hk_kline_from_cache",
    "load_hk_metadata",
    "safe_float",
    # 私有 monkeypatch 绑定名
    "_compute_technical_indicators",
    "_fetch_hk_spot_map",
    "_listing_days_from",
    "_load_hk_kline_from_cache",
    "_safe_float",
]
