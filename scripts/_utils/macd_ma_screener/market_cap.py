"""scripts._utils.macd_ma_screener.market_cap — 总股本缓存与市值估算。"""

from __future__ import annotations

import time
from pathlib import Path

import baostock as bs
from loguru import logger

from scripts._utils import get_sqlite_conn

from .constants import _SHARE_CAP_TABLE


def _init_share_cap_cache(db_path: Path) -> None:
    """确保总股本缓存表存在。"""
    conn = get_sqlite_conn(db_path)
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_SHARE_CAP_TABLE} ("
        "ticker TEXT NOT NULL, quarter TEXT NOT NULL, total_share_wan REAL,"
        "updated_at TEXT DEFAULT (datetime('now')),"
        "PRIMARY KEY (ticker, quarter))"
    )
    conn.commit()
    conn.close()


def load_market_cap(
    results: list[dict[str, object]], cache_db: Path, quarters: list[str]
) -> int:
    """baostock query_profit_data.totalShare + 收盘价估算总市值（亿元）。

    总股本（万股）× 最新收盘价 ÷ 1e8 = 亿元。结果缓存到 share_cap_cache 表。
    返回成功获取股本的只数。
    """
    _init_share_cap_cache(cache_db)

    # 读缓存
    conn = get_sqlite_conn(cache_db)
    cached: dict[str, dict[str, float]] = {}
    for tk, q, val in conn.execute(f"SELECT ticker, quarter, total_share_wan FROM {_SHARE_CAP_TABLE}"):
        if val and val > 0:
            cached.setdefault(tk, {})[q] = val
    conn.close()

    # 确定每只需查的报告期
    need_fetch: set[str] = set()
    total_shares_map: dict[str, float] = {}
    for r in results:
        tk = str(r["ticker"])
        for q in quarters:
            if q in cached.get(tk, {}):
                total_shares_map[tk] = cached[tk][q]
                break
        else:
            need_fetch.add(tk)

    fetched: dict[str, float] = {}
    fetched_quarter: dict[str, str] = {}
    if need_fetch:
        remaining: set[str] = set(need_fetch)
        for attempt in range(3):
            if not remaining:
                break
            try:
                bs.login()
                try:
                    for tk in sorted(remaining):
                        got = False
                        for year_q in quarters:
                            year, quarter = year_q.split("-")
                            try:
                                rs = bs.query_profit_data(code=tk, year=year, quarter=quarter)
                                while rs.next():
                                    row = rs.get_row_data()
                                    val = float(row[9]) if row[9] else 0.0
                                    if val > 0:
                                        fetched[tk] = val
                                        fetched_quarter[tk] = year_q
                                        got = True
                                        break
                            except Exception as e:
                                logger.warning(f"baostock 获取 {tk} 筹码集中度失败，已跳过: {e}")
                                continue
                            if got:
                                break
                        if got:
                            remaining.discard(tk)
                finally:
                    bs.logout()
            except Exception as e:
                logger.warning(f"⚠️ baostock 总股本查询中断（第 {attempt + 1} 轮，登录/退出）: {str(e)[:80]}")
            if remaining and attempt < 2:
                logger.info(f"  第 {attempt + 1} 轮后仍缺 {len(remaining)} 只股本，30s 后重试")
                time.sleep(30)
        if remaining:
            logger.warning(f"  股本最终缺失 {len(remaining)} 只（市值视为 None 剔除）")

    # 写回缓存
    if fetched:
        wconn = get_sqlite_conn(cache_db)
        for tk, val in fetched.items():
            wconn.execute(
                f"INSERT OR REPLACE INTO {_SHARE_CAP_TABLE} (ticker, quarter, total_share_wan) "
                "VALUES (?, ?, ?)",
                (tk, fetched_quarter.get(tk, quarters[0]), val),
            )
        wconn.commit()
        wconn.close()

    for tk, val in fetched.items():
        total_shares_map[tk] = val

    # 计算市值
    for r in results:
        tk = str(r["ticker"])
        ts_wan = total_shares_map.get(tk, 0.0)
        close_raw = r.get("close")
        close_val = float(close_raw) if isinstance(close_raw, (int, float)) else 0.0
        r["market_cap"] = round(ts_wan * close_val / 1e8, 1) if (ts_wan > 0 and close_val > 0) else None
    return len(fetched) + sum(1 for r in results if cached.get(str(r["ticker"])))


def apply_market_cap_filter(
    results: list[dict[str, object]], min_cap_yi: float = 50.0
) -> tuple[list[dict[str, object]], int]:
    """剔除总市值 < min_cap_yi 亿元的股票。市值缺失（baostock 不可达时）不剔除。"""
    kept: list[dict[str, object]] = []
    removed = 0
    for r in results:
        cap = r.get("market_cap")
        cap_num = float(cap) if isinstance(cap, (int, float)) else None
        if cap_num is not None and cap_num < min_cap_yi:
            removed += 1
            continue
        kept.append(r)
    return kept, removed
