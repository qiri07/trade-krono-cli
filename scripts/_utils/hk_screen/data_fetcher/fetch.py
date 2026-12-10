"""scripts._utils.hk_screen.data_fetcher.fetch — 港股数据源读取。

职责：
  · 从本地缓存获取港股 ticker 列表 / K 线 / 元数据
  · akshare 兜底获取港股列表与港股通成分股
"""

from __future__ import annotations

import pickle
import sqlite3
from io import BytesIO
from typing import Any  # 元数据值类型混杂（float/int/bool/str/None），Any 为合理

import pandas as pd
from loguru import logger

from scripts._utils import get_cache_db_path, get_sqlite_conn
from scripts.hk_screen.metadata_store import read_hk_metadata


def get_hk_stock_list_from_cache() -> list[str]:
    """从本地缓存数据库获取所有港股 ticker（按 ticker 升序）。

    Returns:
        港股 ticker 列表，如 ``["hk.00700", "hk.00941", ...]``。
    """
    db_path = get_cache_db_path()
    if not db_path.exists():
        logger.warning("⚠️  本地缓存数据库不存在，尝试从 akshare 获取港股列表")
        return get_hk_stock_list_from_akshare()

    try:
        conn = get_sqlite_conn(db_path, readonly=True)
        try:
            rows = conn.execute(
                "SELECT DISTINCT ticker FROM kline_cache "
                "WHERE ticker LIKE 'hk.%' ORDER BY ticker"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        logger.warning(f"⚠️  从本地缓存获取港股列表失败: {e}，尝试从 akshare 获取")
        return get_hk_stock_list_from_akshare()

    tickers = [r[0] for r in rows]
    logger.info(f"✅ 从本地缓存获取到 {len(tickers)} 只港股")
    return tickers


def get_hk_stock_list_from_akshare() -> list[str]:
    """从 akshare 获取全量港股代码列表（失败返回空列表）。

    Returns:
        港股 ticker 列表，如 ``["hk.00700", ...]``。
    """
    import time

    import akshare as ak

    logger.info("📊 正在从 akshare 获取全量港股列表...")
    for attempt in range(3):
        try:
            df = ak.stock_hk_spot_em()
            if df is not None and not df.empty:
                codes = df["代码"].astype(str).str.zfill(5).tolist()
                tickers = [f"hk.{code}" for code in codes]
                logger.info(f"✅ 获取到 {len(tickers)} 只港股（东财）")
                return tickers
        except Exception as e:  # akshare 内部异常类型不稳定，网络层统一兜底
            logger.warning(f"东财港股列表失败（第{attempt + 1}次）: {e}")
            time.sleep(2)

    try:
        df = ak.stock_hk_spot()
        if df is not None and not df.empty:
            codes = df["代码"].astype(str).str.zfill(5).tolist()
            tickers = [f"hk.{code}" for code in codes]
            logger.warning(f"⚠️  已回退新浪港股列表（{len(tickers)} 只）")
            return tickers
    except Exception as e:  # 网络层异常类型不稳定
        logger.warning(f"新浪港股列表也失败: {e}")

    logger.error("❌ 无法获取港股列表")
    return []


def get_hk_connect_stocks() -> set[str] | None:
    """获取港股通成分股清单。

    Returns:
        港股通标的 ticker 集合；**获取失败或为空时返回 None（未知）**，
        避免把「接口失败」误判为「全部不在港股通」。
    """
    import akshare as ak

    logger.info("📊 正在获取港股通成分股清单...")
    try:
        df = ak.stock_hk_ggt_components_em()
        if df is None or df.empty:
            logger.warning("⚠️  港股通成分股清单为空，标记为未知（不做剔除）")
            return None

        code_col = next((c for c in df.columns if "代码" in c), None)
        if code_col is None:
            logger.warning("⚠️  无法识别港股通清单代码列，标记为未知")
            return None

        codes = df[code_col].astype(str).str.zfill(5).tolist()
        tickers = {f"hk.{code}" for code in codes}
        logger.info(f"✅ 获取到 {len(tickers)} 只港股通标的")
        return tickers
    except Exception as e:  # 网络层异常类型不稳定，统一兜底为「未知」
        logger.warning(f"⚠️  获取港股通成分股失败: {e}，标记为未知（不做剔除）")
        return None


def load_hk_kline_from_cache(tickers: list[str]) -> dict[str, pd.DataFrame]:
    """从本地缓存加载港股 K 线（按时间升序、重置索引）。

    Args:
        tickers: 港股 ticker 列表。

    Returns:
        ``{ticker: K线 DataFrame}``。
    """
    db_path = get_cache_db_path()
    if not db_path.exists():
        logger.warning("⚠️  本地缓存数据库不存在")
        return {}

    result: dict[str, pd.DataFrame] = {}
    conn = get_sqlite_conn(db_path, readonly=True)
    try:
        for i in range(0, len(tickers), 500):
            batch = tickers[i : i + 500]
            placeholders = ",".join(["?"] * len(batch))
            rows = conn.execute(
                f"SELECT ticker, data FROM kline_cache WHERE ticker IN ({placeholders})",
                batch,
            ).fetchall()
            for ticker, data_blob in rows:
                try:
                    df = pd.read_pickle(BytesIO(data_blob))
                except (OSError, ValueError, pickle.UnpicklingError) as e:
                    logger.debug(f"读取 {ticker} K 线缓存失败: {e}")
                    continue
                if df is None or df.empty or "timestamps" not in df.columns:
                    continue
                df = df.copy()
                df["timestamps"] = pd.to_datetime(df["timestamps"])
                result[ticker] = df.sort_values("timestamps").reset_index(drop=True)
    finally:
        conn.close()

    logger.info(f"✅ 从本地缓存加载了 {len(result)} 只港股 K 线数据")
    return result


def load_hk_metadata(tickers: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """读取本地港股元数据（``hk_metadata`` 表）。

    Args:
        tickers: 指定 ticker 列表；``None`` 表示全表。

    Returns:
        ``{ticker: 元数据字典}``；表不存在或为空时返回空字典。
    """
    db_path = get_cache_db_path()
    if not db_path.exists():
        return {}
    conn = get_sqlite_conn(db_path, readonly=True)
    try:
        return read_hk_metadata(conn, tickers)
    except sqlite3.Error as e:
        logger.warning(f"⚠️  读取 hk_metadata 失败: {e}")
        return {}
    finally:
        conn.close()
