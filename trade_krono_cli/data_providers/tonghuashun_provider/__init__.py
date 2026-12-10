"""data_providers.tonghuashun_provider — 同花顺（fuyao）金融数据 API Provider。

基于 https://fuyao.aicubes.cn/ 的 REST API，通过 X-api-key 鉴权。
支持：
  · K 线（历史日线，前复权）
  · 实时行情快照（批量）
  · 股票元数据（名称、交易所后缀）

  环境变量（优先读取 HITHINK_FINANCE_API_KEY，兼容 FUYAO_API_KEY）：
  HITHINK_FINANCE_API_KEY — 同花顺 API Key（必填）

API 文档：https://fuyao.aicubes.cn/llms-full.txt
"""

from __future__ import annotations

# 为了测试兼容性，暴露 time 模块（测试会 patch tonghuashun_provider.time.sleep）
import time  # noqa: F401

# 导入配置常量
from trade_krono_cli.data_providers.tonghuashun_provider.config import (  # noqa: F401
    _BASE_URL,
    _ENV_MAX_PER_SECOND,
    _ENV_MIN_INTERVAL,
    _THS_MAX_PER_SECOND,
    _THS_MIN_INTERVAL,
)

# 导入 HTTP 客户端（Session 管理、请求发送）
from trade_krono_cli.data_providers.tonghuashun_provider.http_client import (  # noqa: F401
    _close_session,
    _ensure_session,
    _get,
    _headers,
    _session,
    _session_lock,
)

# 导入解析工具
from trade_krono_cli.data_providers.tonghuashun_provider.parsers import (  # noqa: F401
    _date_to_ms,
    _thscode_to_ticker,
    _ticker_to_thscode,
    fetch_industry_from_akshare,
    fetch_pe_pb_industry_from_tencent,
    parse_kline_data,
    parse_quote_data,
)

# 导入 Provider 类
from trade_krono_cli.data_providers.tonghuashun_provider.provider import (  # noqa: F401
    TongHuaShunProvider,
)

# 导入限流器（模块级状态与函数，测试会 patch 这些）
from trade_krono_cli.data_providers.tonghuashun_provider.rate_limiter import (  # noqa: F401
    _THS_REQUEST_LOCK,
    _THS_REQUEST_LOG,
    _ths_limits,
    _ths_wait_for_rate_limit,
    reset_ths_rate_limiter,
)

__all__ = [
    # 配置常量
    "_BASE_URL",
    "_THS_MAX_PER_SECOND",
    "_THS_MIN_INTERVAL",
    "_ENV_MAX_PER_SECOND",
    "_ENV_MIN_INTERVAL",
    # 限流器
    "_THS_REQUEST_LOCK",
    "_THS_REQUEST_LOG",
    "_ths_limits",
    "_ths_wait_for_rate_limit",
    "reset_ths_rate_limiter",
    # HTTP 客户端
    "_session",
    "_session_lock",
    "_ensure_session",
    "_close_session",
    "_headers",
    "_get",
    # 解析工具
    "_date_to_ms",
    "_ticker_to_thscode",
    "_thscode_to_ticker",
    "parse_kline_data",
    "parse_quote_data",
    "fetch_pe_pb_industry_from_tencent",
    "fetch_industry_from_akshare",
    # Provider 类
    "TongHuaShunProvider",
    # 测试兼容
    "time",
]
