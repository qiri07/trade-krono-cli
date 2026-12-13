"""scripts._utils.kline_share — 进程内日线复用缓存。

在单个选股/扫描进程内，多只股票的 K 线会被反复从 SQLite 读取。
本模块提供模块级内存缓存，按 ticker 缓存已反序列化的 K 线 DataFrame，
避免重复的 SQLite 查询与 pickle 反序列化，适用于 universe_filter 等
逐只读取日线的场景。

缓存策略：
  - 模块级 OrderedDict LRU 缓存，key 为归一化后的 ticker（如 sh.600519）
  - 首次读取时从 kline_cache 表取最新一条记录，反序列化后缓存
  - 后续请求直接命中内存，无需再访问 SQLite
  - 缓存超过 _MAX_CACHE_SIZE 时剔除最久未使用的条目；超过 _CACHE_TTL_SECONDS
    未访问的条目视为过期并重新从 SQLite 加载
  - 提供 clear_cache() 供测试/重置使用
"""

from __future__ import annotations

import sqlite3
import time
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from threading import RLock

import pandas as pd

from scripts._utils.ticker import normalize_ticker_key
from scripts._utils.universe import get_sqlite_conn

# 模块级缓存：{normalized_ticker: (cache_time, DataFrame)}
# OrderedDict 保持插入/访问顺序，用于 LRU 剔除
_cache: OrderedDict[str, tuple[float, pd.DataFrame]] = OrderedDict()
_lock = RLock()

# 缓存上限：最多缓存 200 只股票的日线，超出时剔除最久未使用条目
_MAX_CACHE_SIZE = 200
# 缓存 TTL：1 小时后条目过期，重新从 SQLite 加载
_CACHE_TTL_SECONDS = 3600.0


def clear_cache() -> None:
    """清空进程内 K 线缓存（测试/重置用）。"""
    with _lock:
        _cache.clear()


def _evict_expired_and_lru() -> None:
    """剔除过期条目，并在缓存超过上限时剔除最久未使用条目（须在锁保护下调用）。"""
    now = time.time()
    # 先剔除过期条目
    expired = [k for k, (ts, _) in _cache.items() if now - ts > _CACHE_TTL_SECONDS]
    for k in expired:
        del _cache[k]
    # 再按 LRU 剔除至上限以内
    while len(_cache) > _MAX_CACHE_SIZE:
        _cache.popitem(last=False)


def get_kline_cached(
    ticker: str,
    db_path: str | None = None,
    date_str: str | None = None,
    tail_rows: int | None = None,
) -> pd.DataFrame | None:
    """从缓存或 SQLite 获取单只股票的日线 DataFrame。

    缓存命中时直接返回内存副本（不拷贝，调用方应按需自行 .copy()）。
    缓存未命中时从 kline_cache 读取该 ticker 数据最全的一条记录（优先选取
    序列化体积最大的片段，体积相同时取 end 最晚的那条），避免“今日单行”
    短段遮挡完整历史；反序列化后写入缓存。

    Parameters
    ----------
    ticker : str
        股票代码，支持带前缀（sh.600519）或 6 位裸代码。
    db_path : str | None
        缓存数据库路径；None 时使用默认 pipeline_cache.db。
    date_str : str | None
        分析日期（YYYY-MM-DD）。提供时仅保留 <= 该日期的行，并按时间升序返回。
    tail_rows : int | None
        仅保留最后 N 行（指标计算只需尾部数据时避免全量反序列化开销的
        下游处理）；None 时返回全量历史。日期截断先执行，再截尾部。

    Returns
    -------
    pd.DataFrame | None
        清洗后的日线 DataFrame（含 timestamps/open/high/low/close/volume/amount），
        无数据时返回 None。
    """
    norm = normalize_ticker_key(ticker)
    now = time.time()

    # ── 快速路径：缓存命中（锁内仅字典操作）──
    with _lock:
        entry = _cache.get(norm)
        if entry is not None and now - entry[0] <= _CACHE_TTL_SECONDS:
            df = entry[1]
            # 命中：移动到尾部（最近使用），刷新时间戳
            _cache.move_to_end(norm)
            _cache[norm] = (now, df)
        else:
            if entry is not None:
                del _cache[norm]  # TTL 过期，移除陈旧条目
            df = None

    if df is None:
        # ── 慢路径：SQLite 读取在锁外执行，多线程可真正并行 ──
        # （_load_from_sqlite 每次自建连接，WAL + busy_timeout 保证并发安全）
        df = _load_from_sqlite(norm, db_path)
        if df is None:
            return None
        # 双检：并发下另一线程可能已补齐缓存，丢弃本次结果避免重复占内存
        with _lock:
            entry = _cache.get(norm)
            if entry is None or now - entry[0] > _CACHE_TTL_SECONDS:
                _cache[norm] = (now, df)
                _evict_expired_and_lru()

    if df.empty:
        return None

    # ── 日期截断 + 尾部截取（锁外执行；产生新副本，不污染缓存）──
    if date_str is not None or tail_rows is not None:
        ts_col = "timestamps" if "timestamps" in df.columns else "date"
        if ts_col is not None and date_str is not None:
            df = df[df[ts_col] <= pd.Timestamp(date_str)]
        if tail_rows is not None and len(df) > tail_rows:
            df = df.tail(tail_rows)
        if df.empty:
            return None
        return df.reset_index(drop=True)

    return df.copy()


def _load_from_sqlite(norm_ticker: str, db_path: str | None) -> pd.DataFrame | None:
    """从 kline_cache 读取单只股票的 K 线记录。

    同一只股票可能存在多个重叠片段（增量同步按天追加新片段、复权修复后
    产生新版本等）。按 `end` 降序取第一条会把体积极小的“今日单行”
    片段选中，从而遮挡完整历史片段，导致下游选股步骤因 K 线长度不足
    全军覆没。因此优先选取序列化体积最大（即包含行数最多、历史最完整）
    的片段，体积相同时再取 `end` 最晚的那条。
    """
    from scripts._utils.metadata import get_cache_db_path

    if db_path is None:
        db_path = str(get_cache_db_path())

    conn: sqlite3.Connection | None = None
    try:
        conn = get_sqlite_conn(Path(db_path))
        row = conn.execute(
            "SELECT data FROM kline_cache WHERE ticker = ? "
            "ORDER BY length(data) DESC, end DESC LIMIT 1",
            (norm_ticker,),
        ).fetchone()
        if not row or row[0] is None:
            return None
        df = pd.read_pickle(BytesIO(row[0]))
        if not isinstance(df, pd.DataFrame) or df.empty:
            return None
        # 统一时间列名与排序
        ts_col = "timestamps" if "timestamps" in df.columns else ("date" if "date" in df.columns else None)
        if ts_col is not None:
            df[ts_col] = pd.to_datetime(df[ts_col], errors="coerce")
            df = df.sort_values(ts_col).reset_index(drop=True)
        return df
    except (OSError, ValueError, EOFError, sqlite3.Error) as exc:
        # 读取失败不阻断主流程，返回 None 由调用方处理
        from loguru import logger

        logger.debug(f"{norm_ticker} K 线缓存读取失败: {exc}")
        return None
    finally:
        if conn is not None:
            conn.close()


def preload_klines(
    tickers: list[str],
    db_path: str | None = None,
    date_str: str | None = None,
    tail_rows: int | None = None,
) -> dict[str, pd.DataFrame]:
    """批量预加载多只股票的日线到内存缓存。

    Parameters
    ----------
    tickers : list[str]
        股票代码列表。
    db_path : str | None
        缓存数据库路径。
    date_str : str | None
        分析日期，用于截断每只股票的 K 线。

    Returns
    -------
    dict[str, pd.DataFrame]
        成功加载的 ticker -> DataFrame 映射（key 为归一化后的 ticker）。
    """
    loaded: dict[str, pd.DataFrame] = {}
    for ticker in tickers:
        df = get_kline_cached(
            ticker, db_path=db_path, date_str=date_str, tail_rows=tail_rows
        )
        if df is not None:
            loaded[normalize_ticker_key(ticker)] = df
    return loaded


__all__ = [
    "clear_cache",
    "get_kline_cached",
    "preload_klines",
]
