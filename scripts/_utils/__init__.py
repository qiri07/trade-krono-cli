#!/usr/bin/env python3
"""scripts 目录共享工具函数（兼容重导出层）。

本模块为兼容层：核心功能已按职责拆分至子模块，此处统一重导出，
保证现有 `from scripts._utils import ...` 不做任何改动即可继续工作。

子模块职责：
  - scripts._utils.constants：共享常量（ST/北交所/ETF 前缀、PE/市值阈值、STOCK_NAMES）
  - scripts._utils.ticker：Ticker 归一化与市场判断
  - scripts._utils.metadata：metadata.json 元数据索引与剔除原因
  - scripts._utils.universe：统一股票池过滤引擎
  - scripts._utils.kline_share：进程内日线复用缓存
  - scripts._utils.valuation_snapshot：公共 PE/估值快照缓存
  - scripts._utils.provider_chain：provider 链配置（providers.yaml 解析）
  - scripts._utils.data_freshness：缓存新鲜度检查、增量同步触发、复权基准校验

本模块仅保留少量依赖模块自身命名空间的本地函数（``expected_trading_day`` 需 patch
``scripts._utils.datetime`` 生效），其余均为重导出。
"""

from __future__ import annotations

import logging
import os
import sqlite3  # noqa: F401  (重导出：测试 patch scripts._utils.sqlite3.connect 需要)
import subprocess  # noqa: F401  (供 _trigger_sync 使用；保留向后兼容)
from collections.abc import Sequence
from datetime import datetime  # noqa: F401  (重导出：测试 patch scripts._utils.datetime 需要)
from pathlib import Path
from typing import Any

import pandas as pd  # noqa: F401  (check_kline_regime 使用；保留向后兼容)
import requests  # noqa: F401  (fetch_hk_pe_snapshot 使用；保留向后兼容)

logger = logging.getLogger(__name__)

try:
    import yaml  # noqa: F401, PLC0415  (重导出：供 provider_chain 模块使用)

    _YAML_AVAILABLE = True
except ImportError:
    _YAML_AVAILABLE = False

# ═════════════════════════════════════════════════════════
# 从子模块重导出所有公共名称（保持向后兼容）
# ═════════════════════════════════════════════════════════

# ── constants ──
from scripts._utils.constants import (  # noqa: E402, F401
    BSE_CODE_PREFIXES,
    BSE_TICKER_PREFIXES,
    ETF_SH_PREFIXES,
    ETF_SZ_PREFIXES,
    FAILED_MIN_RECORDS,
    MARKET_CLOSE_HOUR,
    MARKET_CLOSE_MINUTE,
    MIN_MARKET_CAP_YI,
    PE_MAX_TECH,
    PE_MAX_VALUE,
    ST_NAME_KEYWORDS,
    ST_NAME_KEYWORDS_MINIMAL,
    ST_NAME_PREFIXES,
    STOCK_NAMES,
)

# ── data_freshness —— 缓存新鲜度检查、增量同步触发、复权基准校验 ──
from scripts._utils.data_freshness import (  # noqa: E402, F401
    _default_cache_db,
    _get_cache_latest_date,
    _trigger_sync,
    check_data_freshness,
    check_kline_regime,
)

# CACHE_DB 绑定在本模块命名空间，以便 patch("scripts._utils.CACHE_DB") 生效。
CACHE_DB: Path = _default_cache_db()

# ── kline_share —— 进程内日线复用缓存 ──
from scripts._utils.kline_share import (  # noqa: E402, F401
    get_kline_cached,
)

# ── metadata ──
from scripts._utils.metadata import (  # noqa: E402, F401
    exclusion_reason,
    get_cache_db_path,
    load_metadata_index,
)

# ── provider_chain —— provider 链配置 ──
from scripts._utils.provider_chain import (  # noqa: E402, F401
    _HARDCODED_PROVIDER_CHAINS,
    PROVIDERS_CONFIG_FILE,
    _hardcoded_chain,
    _provider_config_cache,
    get_provider_chain,
    load_provider_config,
    reset_providers_config,
    set_providers_config_file,
)

# ── ticker ──
from scripts._utils.ticker import (  # noqa: E402, F401
    is_bse_code,
    is_bse_or_hk,
    is_convertible_bond_ticker,
    is_etf_ticker,
    is_index_ticker,
    is_st_name,
    is_valid_astock,
    market_key,
    normalize_ticker_key,
    strip_ticker_prefix,
    ticker_to_thscode,
)

# ── universe ──
from scripts._utils.universe import (  # noqa: E402, F401
    filter_stock_universe,
    get_all_tickers,
    get_astock_tickers,
    get_sqlite_conn,
)

# ── valuation_snapshot —— 公共 PE/估值快照缓存 ──
from scripts._utils.valuation_snapshot import (  # noqa: E402, F401
    fetch_pe_snapshot,
)

# ═════════════════════════════════════════════════════════
# 本地定义（非重导出，需依赖本模块命名空间）
# ════════════════════════════════════════════════════════


def expected_trading_day(now: datetime | None = None) -> str:
    """返回此刻应已落库的最近交易日（YYYY-MM-DD）。

    收盘后（>= 15:00）返回当日；盘中返回上一交易日；周末回退到周五。
    本函数在 ``__init__.py`` 命名空间内直接实现（而非委托子模块），
    使测试 patch ``scripts._utils.datetime`` 能正确生效。

    Args:
        now: 用于测试注入的时间，缺省取 ``datetime.now()``。

    Returns:
        日期字符串，如 ``2026-11-10``。

    Note:
        ``TRADE_KRONO_FORCE_DATE`` 环境变量可强制指定交易日（YYYY-MM-DD），
        用于补跑历史日期流程；未设置或为空时按时间推算。
    """
    from datetime import timedelta

    force = os.getenv("TRADE_KRONO_FORCE_DATE", "").strip()
    if force:
        return force

    current = now or datetime.now()
    day = current.date()
    after_close = (current.hour, current.minute) >= (MARKET_CLOSE_HOUR, MARKET_CLOSE_MINUTE)
    if day.weekday() >= 5:  # 周六/周日 → 回退到周五
        day -= timedelta(days=day.weekday() - 4)
    elif not after_close:
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day.strftime("%Y-%m-%d")


# 盘后固定价格交易窗口（15:05-15:30，2026-07-06 起扩展至全部 A 股及 ETF）
POST_CLOSE_WINDOW_START = (15, 5)
POST_CLOSE_WINDOW_END = (15, 30)


def is_post_close_trading_window(now: datetime | None = None) -> bool:
    """判断当前时刻是否处于盘后固定价格交易窗口（15:05-15:30）。

    盘后固定价格交易以当日收盘价成交，适合收盘后生成的选股信号
    在次日开盘前/当日盘后执行。周末/节假日无窗口（粗略按工作日判断）。

    Args:
        now: 用于测试注入的时间，缺省取 ``datetime.now()``。

    Returns:
        是否在盘后固定价格交易窗口内。
    """
    current = now or datetime.now()
    if current.weekday() >= 5:
        return False
    hm = (current.hour, current.minute)
    return POST_CLOSE_WINDOW_START <= hm <= POST_CLOSE_WINDOW_END


def _get_expected_date() -> str:
    """计算期望的缓存日期（最近交易日，收盘后 ≥15:00 返回当日，盘中返回上一交易日，周末回退到周五）。

    与 :func:`expected_trading_day` 口径保持一致，避免 check_data_status /
    retry_missing_history / data_backfill / check_data_freshness 与 flow_runner /
    fill_missing 使用两套日期判定逻辑。
    """
    return expected_trading_day()


def fetch_hk_pe_snapshot(
    tickers: list[str], batch_size: int = 50
) -> dict[str, dict[str, Any]]:
    """批量获取港股的 PE_TTM 和名称（通过腾讯行情接口 qt.gtimg.cn/q=hk{code}）。

    这是专门为港股设计的元数据获取函数，因为港股不使用同花顺 Fuyao API，
    而使用腾讯行情接口。每批最多 50 只股票。

    Parameters
    ----------
    tickers : list[str]
        港股 ticker 列表，格式如 ``hk.00700``、``hk.09988``。
    batch_size : int
        每批请求数量，默认 50。

    Returns
    -------
    dict[str, dict[str, Any]]
        6位代码到信息的映射，如 ``{"00700": {"pe": 12.5, "name": "腾讯控股"}}``。
        获取失败或 PE 为空的股票不会出现在结果中。
    """
    import time as _time

    result: dict[str, dict[str, Any]] = {}
    for i in range(0, len(tickers), batch_size):
        batch = tickers[i : i + batch_size]
        codes = ",".join(t.replace("hk.", "") for t in batch)
        url = f"https://qt.gtimg.cn/q=hk{codes}"
        try:
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            for line in r.text.strip().split(";"):
                line = line.strip()
                if not line:
                    continue
                try:
                    raw_code = ""
                    prefix, data = line.split("=", 1)
                    raw_code = prefix.replace("v_", "").lower()
                    parts = data.strip('"').split("~")
                    if len(parts) < 40:
                        continue
                    name = parts[1].strip() if len(parts) > 1 else ""
                    pe_raw = parts[39]
                    if not pe_raw or pe_raw == "--":
                        continue
                    try:
                        pe_f = float(pe_raw)
                    except (TypeError, ValueError):
                        continue
                    result[raw_code] = {"pe": pe_f, "name": name}
                except Exception:
                    logger.debug(f"港股 PE 解析失败: {raw_code}")
                    continue
        except Exception as e:
            logger.debug(f"港股 PE 获取失败（批次 {i // batch_size + 1}）: {str(e)[:80]}")
            continue
        # 避免频繁请求触发腾讯限流
        if i + batch_size < len(tickers):
            _time.sleep(0.5)
    return result


__all__: Sequence[str] = [  # type: ignore[assignment]
    # 子模块重导出（无需列出，由各子模块 __all__ 管控，此处仅显式导出本模块局部定义）
    "expected_trading_day",
    "is_post_close_trading_window",
    "POST_CLOSE_WINDOW_START",
    "POST_CLOSE_WINDOW_END",
    "_get_expected_date",
    "fetch_hk_pe_snapshot",
    # 兼容性别名（保持与旧版本 scripts._utils 的一致）
    "datetime",
    "sqlite3",
    "subprocess",
    "pd",
    "requests",
    "_YAML_AVAILABLE",
    "get_stock_name",
],



def get_stock_name(ticker: str) -> str:
    """根据股票代码返回对应的 A 股全名。

    支持多种代码格式：
    - 6位纯数字：'600050', '000049', '300910'
    - 带交易所前缀：'sh.600050', 'sz.000049'
    - 混合格式：'01299' (港股，返回代码自身)

    策略：
    1. 先从 STOCK_NAMES 缓存（5510 只 A 股）查找
    2. 未命动，normalize_ticker_key 归一化后再试
    3. 若仍未命中，返回原代码（便于上游容错）

    Args:
        ticker: 股票代码字符串

    Returns:
        股票全名，或未找到时返回原代码字符串
    """

    # 步骤 1：直接用 6 位数字键查找（例如 '600050'、'000049'）
    code_digits = ''.join(filter(str.isdigit, ticker))
    if len(code_digits) == 6:
        name = STOCK_NAMES.get(code_digits)
        if name:
            return name

    # 步骤 2：归一化后查找（处理 sh./sz. 前缀等）
    normalized = normalize_ticker_key(ticker)
    code_from_norm = ''.join(filter(str.isdigit, normalized))
    if len(code_from_norm) == 6:
        name = STOCK_NAMES.get(code_from_norm)
        if name:
            return name

    # 步骤 3：未找到，返回原代码（便于上游容错）
    return ticker
