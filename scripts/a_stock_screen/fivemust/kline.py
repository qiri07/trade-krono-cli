"""scripts.a_stock_screen.fivemust.kline — K 线读取与复权清洗。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from scripts._utils.kline_share import get_kline_cached
from scripts._utils.metadata import get_cache_db_path
from trade_krono_cli.kline_quality import repair_kline

if TYPE_CHECKING:
    import pandas as pd


def _load_kline_to_date(
    ticker: str, date_str: str, db_path: str | Path | None = None
) -> pd.DataFrame | None:
    """从 kline_cache 读取单只股票至 date_str 的日线（升序，不含 date_str 之后）。

    复用 scripts._utils.kline_share.get_kline_cached 的进程内缓存，
    避免逐只重复的 SQLite 查询与 pickle 反序列化。
    """
    if db_path is None:
        db_path = get_cache_db_path()
    db_path_str = str(db_path)
    df = get_kline_cached(ticker, db_path_str, date_str)
    if df is None or df.empty:
        return None
    # 清洗复权口径混入：停牌占位符 + 整段后复权价都会制造假历史高低点，
    # 使 3 年分位/20 日波动率失真（见 trade_krono_cli/kline_quality.py）。
    repaired, report = repair_kline(df, ticker)
    if report.changed:
        logger.debug(
            f"{ticker} K 线清洗：删除占位符 {report.removed_flat_rows} 行，"
            f"重标定 {report.rescaled_rows} 行（{report.basis_breaks} 处跳变）"
        )
    return repaired


def _thscode(bare: str) -> str:
    """把 6 位裸代码转成 buffett_cache 的 thscode（如 600519.SH / 000858.SZ）。"""
    if bare.startswith("6"):
        return f"{bare}.SH"
    return f"{bare}.SZ"


def _load_share_cap(
    conn: sqlite3.Connection, bare: str
) -> float | None:
    """从 pipeline_cache.share_cap_cache 读取最新季度总股本（万股）。

    ticker 可能是 sh.600519 或 600519 两种写法，均尝试匹配。
    """
    candidates = [bare, f"sh.{bare}", f"sz.{bare}"]
    for tk in candidates:
        row = conn.execute(
            "SELECT total_share_wan FROM share_cap_cache WHERE ticker = ? "
            "ORDER BY quarter DESC LIMIT 1",
            (tk,),
        ).fetchone()
        if row and row[0]:
            return float(row[0])
    return None
