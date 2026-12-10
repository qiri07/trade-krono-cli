from __future__ import annotations

import json
import time

from scripts._utils import get_cache_db_path, get_sqlite_conn


def _safe_float(v: object) -> float | None:
    if v is None:
        return None
    if not isinstance(v, (float, str, int)):
        return None
    try:
        f = float(v)
        if f != f or abs(f) == float("inf"):
            return None
        return f
    except (ValueError, TypeError):
        return None


def _load_financial(
    ticker: str,
) -> tuple[dict[str, float | None], str | None]:
    """从 financial_cache 读取最新一期财务指标；缺失/过期返回空 dict。

    返回 (财务指标 dict, industry 字符串或 None)。
    财务指标字段：pe_ttm, pb, roe_median_5y_10y, debt_to_asset
    """
    db_path = get_cache_db_path()
    conn = get_sqlite_conn(db_path)
    try:
        row = conn.execute(
            "SELECT data, created, ttl FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (ticker,),
        ).fetchone()
    finally:
        conn.close()
    if not row or row[0] is None:
        return {}, None
    data, created, ttl = row
    try:
        payload = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return {}, None
    if not isinstance(payload, dict):
        return {}, None
    # 行业分类变动频率极低，即使财务数据已过期仍尽量返回 industry，
    # 避免每次运行都重新调 baostock 查询行业。
    industry = payload.get("industry")
    industry_str: str | None = industry if isinstance(industry, str) else None
    if ttl < 0 or (ttl > 0 and time.time() - created > ttl):
        return {}, industry_str
    return {
        "pe_ttm": _safe_float(payload.get("pe_ttm")),
        "pb": _safe_float(payload.get("pb")),
        "roe": _safe_float(payload.get("roe_median_5y_10y")),
        "debt_to_asset": _safe_float(payload.get("debt_to_asset")),
    }, industry_str


def _check_pe(ticker: str) -> float | None:
    """从 financial_cache 读取最新一期 PE(TTM)；缺失/过期返回 None。"""
    fin, _ = _load_financial(ticker)
    return fin.get("pe_ttm")
