"""trade_krono_cli.data_providers.tencent_provider — 腾讯财经数据源（包）。

从单文件拆分：
  - constants：常量定义
  - parsers：HTTP 请求、数值转换、响应解析
  - quote：代码归一化、批量行情
  - assemble：KlineData 组装
  - provider：TencentProvider 主类

shim 文件 trade_krono_cli/data_providers/tencent_provider.py 仅保留模块级名称绑定，
以保持 `import trade_krono_cli.data_providers.tencent_provider as tp` 与测试
`patch.object(tp, "name", ...)` 契约。
"""

from __future__ import annotations

import urllib.request  # noqa: F401 (重导出，供测试 patch tp.urllib.request)

from .assemble import _assemble_kline  # noqa: F401
from .constants import (  # noqa: F401
    _PERIOD_MAP,
    _QUOTE_BATCH_INTERVAL_SEC,
    _QUOTE_BATCH_SIZE,
    _SH_INDEX,
    _TENCENT_HOST_COOLDOWN_SEC,
    _TENCENT_KLINE_HOSTS,
    _TENCENT_USER_AGENT,
    _TENTINEL_MINUTES,
    _TENTINEL_SPAN_DAYS,
)
from .parsers import (  # noqa: F401
    _host_down_until,
    _iter_quote_blocks,
    _quote_from_values,
    _tencent_http_get,
    _tencent_num,
    _tencent_req_num,
    _tencent_src_date,
)
from .provider import TencentProvider  # noqa: F401
from .quote import _to_tencent_symbol, fetch_quotes_batch  # noqa: F401

__all__ = [
    "TencentProvider",
    "_tencent_http_get",
    "_tencent_num",
    "_tencent_req_num",
    "_tencent_src_date",
    "_iter_quote_blocks",
    "_quote_from_values",
    "_host_down_until",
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
