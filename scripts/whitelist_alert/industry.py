from __future__ import annotations

import json
import threading

from loguru import logger

from scripts._utils import get_cache_db_path, get_sqlite_conn
from trade_krono_cli.bs_session import query_stock_industry

from .constants import (
    _FINANCIAL_NAME_KEYWORDS,
    _KNOWN_FINANCIAL_TICKERS,
    FINANCIAL_INDUSTRY_PREFIXES,
)

_industry_cache: dict[str, str | None] = {}
_industry_lock = threading.Lock()
_bs_industry_unavailable: bool = False


def _write_industry_to_cache(ticker: str, industry_code: str) -> None:
    """把行业代码回写到 financial_cache 的最新一行（仅在已有记录时更新，不插入空壳行）。"""
    db_path = get_cache_db_path()
    conn = get_sqlite_conn(db_path)
    try:
        row = conn.execute(
            "SELECT data, date FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (ticker,),
        ).fetchone()
        if not row:
            return
        data, date_str = row
        if data is not None:
            try:
                payload = json.loads(data)
            except (json.JSONDecodeError, TypeError):
                payload = {}
        else:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload["industry"] = industry_code
        conn.execute(
            "UPDATE financial_cache SET data=? WHERE ticker=? AND date=?",
            (json.dumps(payload, ensure_ascii=False), ticker, date_str),
        )
        conn.commit()
    finally:
        conn.close()


def _get_industry_code(ticker: str) -> str | None:
    """查询行业代码。缓存缺失时调 baostock 并回写财务缓存。

    带进程级缓存，避免同一轮流程中重复网络查询。
    带线程锁，避免多线程并发时重复调用 baostock 或写入竞态。
    baostock 不可用时（如登录黑名单）返回 None，由兜底规则继续识别金融股。
    返回如 "J66"、"J67"、"J68"、"J69" 等，缺失返回 None。
    """
    global _bs_industry_unavailable
    with _industry_lock:
        if ticker in _industry_cache:
            return _industry_cache[ticker]
        if _bs_industry_unavailable:
            return None

    # 缓存缺失，调 baostock（复用 bs_session 的登录与限速管理）。
    # baostock 可能不可用（如登录黑名单、网络中断），此时返回 None，
    # 由 _is_financial_by_fallback 的兜底规则（已知代码 + 名称关键词）
    # 继续识别金融股，避免整个步骤因单一数据源不可用而崩溃。
    try:
        code = query_stock_industry(ticker)
    except Exception:  # noqa: BLE001
        logger.debug(f"{ticker} 行业查询异常，已跳过，将使用兜底规则")
        with _industry_lock:
            _bs_industry_unavailable = True
            _industry_cache[ticker] = None
        return None

    with _industry_lock:
        # 双重检查：另一线程可能在此期间已写入缓存
        if ticker not in _industry_cache:
            if code:
                _write_industry_to_cache(ticker, code)
            _industry_cache[ticker] = code
    return code


def _is_financial_industry(industry_code: str | None) -> bool:
    """判断是否为金融行业（申万一级行业金融类）。

    证监会行业 J 类（金融业）对应申万一级行业中的银行、证券、保险、
    非银行金融、综合金融，负债率天然较高，不纳入资产负债率告警。
    """
    if not industry_code:
        return False
    return any(industry_code.startswith(p) for p in FINANCIAL_INDUSTRY_PREFIXES)


def _is_financial_by_fallback(
    ticker: str, name: str, industry_code: str | None
) -> bool:
    """金融股兜底判断。

    若 baostock 行业查询缺失/非 J 类，但通过已知代码或名称关键词仍可
    判定为金融股，则返回 True，避免金融股误按资产负债率 > 80% 告警。
    仅作为行业查询失效时的二级保险，不替代正常行业代码判断。
    """
    if _is_financial_industry(industry_code):
        return True
    if ticker in _KNOWN_FINANCIAL_TICKERS:
        return True
    return any(kw in name for kw in _FINANCIAL_NAME_KEYWORDS)
