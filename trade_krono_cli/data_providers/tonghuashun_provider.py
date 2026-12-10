"""data_providers.tonghuashun_provider — 同花顺（fuyao）金融数据 API Provider。

基于 https://fuyao.aicubes.cn/ 的 REST API，通过 X-api-key 鉴权。
支持：
  · K 线（历史日线，前复权）
  · 实时行情快照（批量）
  · 股票元数据（名称、交易所后缀）

  环境变量（优先读取 HITHINK_FINANCE_API_KEY，兼容 FUYAO_API_KEY）：
  HITHINK_FINANCE_API_KEY — 同花顺 API Key（必填）

API 文档：https://fuyao.aicubes.cn/llms-full.txt

※ 本文件为薄 shim，纯逻辑已拆分至 tonghuashun_provider/ 包。
   保留模块级名称绑定，供测试 monkeypatch（patch.object(mod, "name", ...)）使用。
"""

from __future__ import annotations

# 导入包内所有公开名称（含测试会 patch 的模块级状态/函数）
from trade_krono_cli.data_providers.tonghuashun_provider import (  # noqa: F401
    _BASE_URL,
    _ENV_MAX_PER_SECOND,
    _ENV_MIN_INTERVAL,
    _THS_MAX_PER_SECOND,
    _THS_MIN_INTERVAL,
    _THS_REQUEST_LOCK,
    _THS_REQUEST_LOG,
    TongHuaShunProvider,
    _close_session,
    _date_to_ms,
    _ensure_session,
    _get,
    _headers,
    _session,
    _session_lock,
    _ths_limits,
    _ths_wait_for_rate_limit,
    _thscode_to_ticker,
    _ticker_to_thscode,
    fetch_industry_from_akshare,
    fetch_pe_pb_industry_from_tencent,
    parse_kline_data,
    parse_quote_data,
    reset_ths_rate_limiter,
    time,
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
