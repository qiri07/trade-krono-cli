"""scripts._utils.macd_ma_screener — MACD+均线 A 股筛选器（包）。

子模块划分：
  constants   — 路径与常量（_RESULTS / _META_FILE / _SHARE_CAP_TABLE）
  models      — MacdMaResult 数据模型
  quarters    — 财务报告期生成（_recent_quarters）
  indicators  — MACD DIF 计算包装（calc_macd_dif）
  names       — 股票名称映射批量解析（_fetch_all_stock_names）
  market_cap  — 总股本缓存与市值估算（load_market_cap / apply_market_cap_filter）
  metadata    — 本地 metadata.json 读取（_load_local_metadata）
  scan        — 全市场技术面扫描（_scan_all）
  orchestrator — run() 总编排
  output      — 结果落盘与飞书推送（_write_result / _push_feishu）

保持与原单模块 scripts/macd_ma_screener.py 的公开 API 一致。
"""

from __future__ import annotations

from .indicators import calc_macd_dif
from .models import MacdMaResult
from .orchestrator import run
from .quarters import _recent_quarters

__all__ = [
    "MacdMaResult",
    "_recent_quarters",
    "calc_macd_dif",
    "run",
]
