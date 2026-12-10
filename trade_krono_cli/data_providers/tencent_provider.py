#!/usr/bin/env python3
"""trade_krono_cli/data_providers/tencent_provider.py — 腾讯财经数据源（向后兼容薄 shim）。

实际实现已拆分至 trade_krono_cli/data_providers/tencent_provider/ 包；
本文件仅保留模块级名称绑定，以保持
`import trade_krono_cli.data_providers.tencent_provider as tp` 与测试
`patch.object(tp, "name", ...)` 契约。
"""

from __future__ import annotations

import urllib.request  # noqa: F401 (重导出，供测试 patch)

from trade_krono_cli.data_providers.tencent_provider import (  # noqa: F401
    _PERIOD_MAP,
    _QUOTE_BATCH_INTERVAL_SEC,
    _QUOTE_BATCH_SIZE,
    _SH_INDEX,
    _TENCENT_HOST_COOLDOWN_SEC,
    _TENCENT_KLINE_HOSTS,
    _TENCENT_USER_AGENT,
    _TENTINEL_MINUTES,
    _TENTINEL_SPAN_DAYS,
    TencentProvider,
    _assemble_kline,
    _fetch_tencent_daily,
    _fetch_tencent_minutes,
    _host_down_until,
    _iter_quote_blocks,
    _quote_from_values,
    _tencent_http_get,
    _tencent_kline_call,
    _tencent_num,
    _tencent_req_num,
    _tencent_src_date,
    _to_tencent_symbol,
    fetch_quotes_batch,
)

__all__ = [
    "TencentProvider",
    "_tencent_http_get",
    "_tencent_num",
    "_tencent_req_num",
    "_tencent_src_date",
    "_iter_quote_blocks",
    "_quote_from_values",
    "_tencent_kline_call",
    "_host_down_until",
    "_fetch_tencent_daily",
    "_fetch_tencent_minutes",
    "_assemble_kline",
    "_to_tencent_symbol",
    "fetch_quotes_batch",
    "_PERIOD_MAP",
    "_TENTINEL_MINUTES",
    "_TENTINEL_SPAN_DAYS",
    "_SH_INDEX",
    "_QUOTE_BATCH_SIZE",
    "_QUOTE_BATCH_INTERVAL_SEC",
    "_TENCENT_USER_AGENT",
    "_TENCENT_KLINE_HOSTS",
    "_TENCENT_HOST_COOLDOWN_SEC",
    "urllib",
]
