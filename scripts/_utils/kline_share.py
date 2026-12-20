"""scripts._utils.kline_share — 进程内日线复用缓存和合并函数。

在单个选股/扫描进程内，多只股票的 K 线会被反复从 SQLite 读取。
本模块提供模块级内存缓存，按 ticker 缓存已反序列化的 K 线 DataFrame，
避免重复的 SQLite 查询与 pickle 反序列化，适用于 universe_filter 等
逐只读取日线的场景。

合并函数 merge_with_cached 供两条同步路径（fill_missing 与 sync_universe）
共享，消除 merge 语义漂移。

缓存策略：
  - 模块级 OrderedDict LRU 缓存，key 为归一化后的 ticker（如 sh.600519）
  - 首次读取时从 kline_cache 表取最新一条记录，反序列化后缓存
  - 后续请求直接命中内存，无需再访问 SQLite
  - 缓存超过 _MAX_CACHE_SIZE 时剔除最久未使用条目；超过 _CACHE_TTL_SECONDS
    未访问的条目视为过期并重新从 SQLite 加载
  - 提供 clear_cache() 供测试/重置使用
"""

from __future__ import annotations

import pickle
import sqlite3
import time
import warnings
from collections import OrderedDict
from io import BytesIO
from threading import RLock
from typing import Any

import pandas as pd

# 模块级缓存：{normalized_ticker: (cache_time, DataFrame)}
# OrderedDict 保持插入/访问顺序，用于 LRU 剔除
_cache: OrderedDict[str, tuple[float, pd.DataFrame]] = OrderedDict()
_lock = RLock()

# 缓存上限：最多缓存 200 只股票的日线，超出时剔除最久未使用条目
_MAX_CACHE_SIZE = 200
# 缓存 TTL：1 小时后条目过期，重新从 SQLite 加载
_CACHE_TTL_SECONDS = 3600.0


# clear_cache 已在模块级定义于第 41 行，此处仅保留向后兼容的导入入口
# (由其他模块 import 时使用，实际逻辑指向模块级 clear_cache)
# 直接使用模块级 clear_cache 即可，无需 redefine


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


def _normalize_ticker(ticker: str) -> str:
    """归一化 ticker 作为缓存/查询键（已带市场前缀者保持原样）。"""
    return ticker


def _load_from_sqlite(norm: str, db: str | None) -> pd.DataFrame | None:
    """从 SQLite kline_cache 读取指定 ticker 的全部日线并合并为一张升序 DataFrame。

    表中每行 ``data`` 为 pickle 序列化的 DataFrame；同一 ticker 可能跨多段
    ``start/end`` 存储，会拼接后按 ``timestamps`` 去重升序。
    ``db`` 为 None 时返回 None（测试层会 monkeypatch 本函数）。
    """
    if db is None:
        return None
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT data FROM kline_cache WHERE ticker=? ORDER BY start, end",
            (norm,),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    dfs: list[pd.DataFrame] = []
    for (data,) in rows:
        if data is None:
            continue
        try:
            dfs.append(pd.read_pickle(BytesIO(data)))
        except Exception:
            try:
                dfs.append(pickle.loads(data))
            except Exception:
                continue
    if not dfs:
        return None
    df = pd.concat(dfs, ignore_index=True)
    if "timestamps" in df.columns:
        df["timestamps"] = pd.to_datetime(df["timestamps"], format="mixed")
        df = (
            df.sort_values("timestamps")
            .drop_duplicates(subset=["timestamps"], keep="last")
            .reset_index(drop=True)
        )
    return df


def get_kline_cached(
    ticker: str,
    cache: str | None = None,
    date_str: str | None = None,
    tail_rows: int | None = None,
) -> pd.DataFrame | None:
    """从内存缓存获取 K 线数据，未命中则从 SQLite 加载并缓存。

    内存缓存始终存储全量（未截断）DataFrame，``date_str``/``tail_rows``
    仅在返回时截断，避免缓存被截断版本污染。

    Args:
        ticker: 标准化 ticker（如 sh.600519）。
        cache: 缓存数据库路径（字符串）。缺省 None 时由
            :func:`_load_from_sqlite` 决定是否可读。
        date_str: 仅保留 <= 该日期的行（YYYY-MM-DD）。
        tail_rows: 仅保留最后 N 行；None 表示不截断。

    Returns:
        升序、含 timestamps/open/high/low/close/volume/amount 列的 DataFrame，
        或 None（无数据）。
    """
    norm = _normalize_ticker(ticker)
    df: pd.DataFrame | None = None

    with _lock:
        _evict_expired_and_lru()
        now = time.time()
        hit = _cache.get(norm)
        if hit is not None:
            ts, df_full = hit
            if now - ts <= _CACHE_TTL_SECONDS:
                _cache.move_to_end(norm)
                df = df_full.copy()
            else:
                del _cache[norm]

    if df is None:
        loaded = _load_from_sqlite(norm, cache)
        if loaded is None or loaded.empty:
            warnings.warn(f"{ticker} K 线缓存加载失败: 无数据", stacklevel=2)
            return None
        with _lock:
            _cache[norm] = (time.time(), loaded.copy())
            while len(_cache) > _MAX_CACHE_SIZE:
                _cache.popitem(last=False)
        df = loaded.copy()

    # 日期截断先执行，再截尾部（不污染缓存中的全量数据）
    if date_str is not None:
        df = df.loc[df["timestamps"] <= pd.Timestamp(date_str)]
    if tail_rows is not None:
        df = df.tail(tail_rows)
    return df


def merge_with_cached(cache: Any, ticker: str, df: pd.DataFrame) -> pd.DataFrame:
    """把新拉取的 K 线与库内已有历史按 timestamps 做并集合并。

    同一交易日以新拉取的数据为准（keep="last"），避免多源复权口径混入时
    保留旧值；库内没有记录时直接返回新数据。合并结果是并集，因此数据源返回的
    序列比库内更短（源头滞后 / 停牌）时不会丢掉已有交易日。

    该函数是两条同步路径（fill_missing 与 sync_universe）的公共 merge 实现，
    消除长期并行维护中的语义漂移风险。

    Args:
        cache: 缓存实例（需实现 ``get_kline`` 方法，如 fill_missing 的 cache
               或 trade_krono_cli 的 cache）。
        ticker: 股票标准化键（如 sh.600519）。
        df: 新拉取的 K 线 DataFrame（需含 ``timestamps`` 列）。

    Returns:
        按 ``timestamps`` 升序、已去重的合并结果。
    """
    fresh = df.copy()
    fresh["timestamps"] = pd.to_datetime(fresh["timestamps"], format="mixed")

    # 上界取远未来，确保库内任何已有记录都参与合并（含历史脏数据 end 超前的情况）
    existing = cache.get_kline(ticker, "2020-01-01", "9999-12-31", "d", "1")
    if existing is None or len(existing) == 0:
        return fresh.sort_values("timestamps").reset_index(drop=True)

    cached = existing.copy()
    cached["timestamps"] = pd.to_datetime(cached["timestamps"], format="mixed")
    # 并集并去重，保留最新值（keep="last")
    with warnings.catch_warnings():
        # pandas 3.x 已移除 pd.ConcatWarning，兼容处理：优先忽略 ConcatWarning，
        # 退化为忽略所有 UserWarning，避免合并时的重复列警告中断流程
        concat_warning = getattr(pd, "ConcatWarning", None) or getattr(
            getattr(pd, "errors", None), "ConcatWarning", None
        )
        if concat_warning is not None:
            warnings.simplefilter("ignore", concat_warning)
        else:
            warnings.simplefilter("ignore", UserWarning)
        combined = pd.concat([cached, fresh], ignore_index=True).drop_duplicates(
            subset=["timestamps"], keep="last"
        )
    return combined.sort_values("timestamps").reset_index(drop=True)


def preload_klines(cache: Any, tickers: list[str]) -> int:
    """预加载多只股票的 K 线到内存缓存（批量预热）。

    Args:
        cache: 缓存实例（需实现 get_kline 方法）。
        tickers: 需要预加载的 ticker 列表。

    Returns:
        成功预加载的股票数量。
    """
    loaded = 0
    for ticker in tickers:
        if get_kline_cached(ticker, cache) is not None:
            loaded += 1
    return loaded


def clear_cache() -> None:
    """清空进程内 K 线缓存（测试/重置用）。"""
    with _lock:
        _cache.clear()
