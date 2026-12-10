"""K 线缓存操作 — get_kline / set_kline / warm_history / get_cached_date_range。"""

from __future__ import annotations

import fcntl
import hashlib
import os
import pickle
import sqlite3
import time
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pandas as pd
from loguru import logger

from trade_krono_cli.cache.base import (
    KLINE_HISTORICAL_TTL,
    Cache,
)
from trade_krono_cli.kline_quality import audit_kline, repair_kline

# 数据完整性协议版本前缀（写入时拼接到数据头部，读取时验证）
_CACHE_FMT_VERSION = b"TKC1"

# 最小 pickle 数据长度（字节），用于判断是否尝试 pickle.loads 回退
MIN_PICKLE_DATA_LENGTH: int = 4

# ═════════════════════════════════════════════════════════════════════
# 跨进程 SQLite 写入锁（P0 优化）
#
# pipeline_cache.db 由多个独立子进程并发访问（sync/sync_etf/whitelist 等）。
# SQLite WAL 模式允许并发读，但写入是串行的。原有的指数退避重试
# 只能缓解，不能根除 "database is locked"。本节提供基于 fcntl 文件锁的
# 跨进程写入串行化，确保同一时刻只有一个进程在写入 DB。
# ═════════════════════════════════════════════════════════════════════

def _sqlite_write_lock_file() -> Path:
    """返回 SQLite 写入锁文件路径（跟随 Settings.cache_dir）。

    历史实现用 ``Path("outputs/cache/sqlite_write.lock")`` 相对 CWD，
    从其他目录启动进程时锁会落到别处，跨进程互斥失效，且测试隔离失效。
    这里统一挂到当前配置的 cache_dir 下，与 ``pipeline_cache.db`` 同目录。
    """
    try:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        cache_dir = Path(get_settings().cache_dir)
    except (ImportError, OSError, ValueError):
        cache_dir = Path("outputs/cache")
    return cache_dir / "sqlite_write.lock"


def _ensure_sqlite_lock_dir() -> Path:
    """确保 SQLite 写入锁文件所在目录存在，并返回锁文件路径。"""
    lock_file = _sqlite_write_lock_file()
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    return lock_file


class sqlite_write_lock:
    """跨进程 SQLite 写入互斥锁（上下文管理器）。

    使用 fcntl 文件锁，确保同一时刻只有一个进程持有锁并写入 DB。
    """

    _fd: int

    def __enter__(self) -> int:
        lock_file = _ensure_sqlite_lock_dir()
        self._fd = os.open(str(lock_file), os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self._fd

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)


def _compute_data_hash(data: bytes) -> str:
    """计算 K 线数据的 SHA-256 校验和（含版本前缀防重放）。"""
    h = hashlib.sha256()
    h.update(_CACHE_FMT_VERSION)
    h.update(data)
    return h.hexdigest()


class KlineCache:
    """K 线缓存操作集。"""

    def __init__(self, cache: Cache) -> None:
        self._cache = cache

    def get_kline(
        self,
        ticker: str,
        start: str,
        end: str,
        freq: str,
        adjustflag: str = "1",
    ) -> pd.DataFrame | None:
        # 查询所有与目标区间有重叠或相邻的记录
        rows = self._cache._query_all(
            "SELECT data, created, ttl, data_hash FROM kline_cache "
            "WHERE ticker=? AND freq=? AND adjustflag=? "
            "AND end >= ? AND start <= ?",  # 重叠或相邻：现有end >= 查询start 且 现有start <= 查询end
            (ticker, freq, adjustflag, start, end),
        )
        if not rows:
            return None
        dfs: list[pd.DataFrame] = []
        for data, created, ttl, data_hash in rows:
            if ttl < 0 or (ttl > 0 and time.time() - created > ttl):
                continue
            # 数据完整性校验（仅对新格式数据验证 hash）
            if data_hash is not None:
                expected = _compute_data_hash(data)
                if expected != data_hash:
                    # 哈希不符说明数据被篡改或写入损坏，跳过该段而不是继续使用
                    logger.error(
                        f"❌ 缓存数据哈希不匹配，已跳过 ticker={ticker} "
                        f"start={start} end={end}"
                    )
                    continue
            try:
                dfs.append(pd.read_pickle(BytesIO(data)))
            except (
                ModuleNotFoundError,
                AttributeError,
                TypeError,
                OSError,
                pickle.UnpicklingError,
            ):
                # pickle.loads 作为回退：仅在数据为合法 pickle 字节时执行
                if isinstance(data, (bytes, bytearray)) and len(data) > MIN_PICKLE_DATA_LENGTH:
                    # 旧格式无 hash，允许降级读取但记录警告
                    if data_hash is None:
                        logger.warning(
                            f"⚠️ 缓存数据为旧格式（无完整性校验），建议重新写入: {ticker}"
                        )
                    try:
                        dfs.append(pickle.loads(data))
                    except Exception as e2:
                        logger.warning(f"⚠️ pickle 回退解析失败: {e2}")
                else:
                    logger.warning("⚠️ 缓存数据格式异常，跳过")
        if not dfs:
            return None
        # 统一各记录 timestamps 为 datetime，防止历史记录(str)与增量记录(datetime64)混型导致排序崩溃
        # format="mixed" 支持同一列内 "2020-01-02" 与 "2020-01-02 00:00:00" 等异构字符串并存
        for i, df in enumerate(dfs):
            if (
                df is not None
                and "timestamps" in df.columns
                and not pd.api.types.is_datetime64_any_dtype(df["timestamps"])
            ):
                dfs[i] = df.assign(timestamps=pd.to_datetime(df["timestamps"], format="mixed"))
        merged = (
            pd.concat(dfs)
            .drop_duplicates(subset=["timestamps"], keep="last")
            .sort_values("timestamps")
        )
        # 裁剪到请求的日期范围
        mask = (merged["timestamps"] >= start) & (merged["timestamps"] <= end)
        result = merged.loc[mask].reset_index(drop=True)
        # 清洗复权口径混入（停牌占位符 / 整段后复权价）。不同段前复权基准不一致
        # 会在边界制造 50% 以上的假跳变，使价格分位、波动率、突破判定全部失真。
        # 仅对前复权（adjustflag="1"）生效：不复权数据允许真实除权跳空。
        if adjustflag == "1":
            repaired, _ = repair_kline(result, ticker)
            return repaired
        return result

    def set_kline(
        self,
        ticker: str,
        start: str,
        end: str,
        freq: str,
        df: pd.DataFrame,
        ttl: float = 86400,
        adjustflag: str = "1",
    ) -> None:
        # 写入口径统一：同一交易日只保留一条记录（后写覆盖先写）。
        # 多源/多次合并曾出现同日期重复行（复权口径或成交量单位不同），
        # 会放大均线与量价指标，必须在此拦截。
        if "timestamps" in df.columns and df["timestamps"].duplicated().any():
            before = len(df)
            df = (
                df.drop_duplicates(subset="timestamps", keep="last")
                .sort_values("timestamps")
                .reset_index(drop=True)
            )
            logger.warning(f"⚠️  {ticker} 写入前去重：{before} → {len(df)} 行（同日期重复记录）")

        # ── 入库前清洗 + 体检 ──────────────────────────────────────────
        # 合并分片是复权口径混入的主要入口；不看门就写会让脏数据固化，
        # 污染所有下游的价格分位/波动率/突破判定。
        # 仅前复权（adjustflag="1"）做重标定：不复权数据允许真实除权跳空。
        if adjustflag == "1":
            repaired, repair_report = repair_kline(df, ticker)
            if repaired is not None:
                df = repaired
            if repair_report.changed:
                logger.debug(
                    f"{ticker} 入库前修复复权污染：删除占位符 "
                    f"{repair_report.removed_flat_rows} 行，重标定 "
                    f"{repair_report.rescaled_rows} 行"
                )
            # 修复后仍异常（如减法复权、数据源坏行）时明确告警，不静默入库。
            incoming_audit = audit_kline(df, ticker)
            if incoming_audit.severe:
                logger.warning(
                    f"⚠️  {ticker} K 线入库体检异常（{incoming_audit.describe()}），"
                    f"数据仍写入但已标记，请运行 scripts/repair_kline_cache.py 复核"
                )
            if not df.empty and "timestamps" in df.columns:
                start = df["timestamps"].min().strftime("%Y-%m-%d")
                end = df["timestamps"].max().strftime("%Y-%m-%d")

        buf = BytesIO()
        df.to_pickle(buf)
        buf.seek(0)
        raw_bytes = buf.read()
        buf.seek(0)
        data_hash = _compute_data_hash(raw_bytes)

        # 多线程/多进程环境下 SQLite 可能出现 "database is locked" 错误，
        # 通过跨进程文件锁串行化写入 + 指数退避重试处理并发写冲突。
        delay = 0.2
        last_err: Exception | None = None
        for attempt in range(8):
            try:
                with sqlite_write_lock():
                    self._cache._transaction(
                        lambda conn: self._set_kline(
                            conn,
                            ticker,
                            start,
                            end,
                            freq,
                            raw_bytes,
                            data_hash,
                            ttl,
                            adjustflag,
                        )
                    )
                return
            except sqlite3.IntegrityError as e:
                # 旧表 PK 为 (ticker,start,end,freq)，同一区间不同 adjustflag 会冲突。
                # 不覆盖既有数据，也不阻断调用方（下次读取未命中会重新拉取）。
                logger.warning(
                    f"⚠️ 缓存主键冲突，跳过本次写入 ticker={ticker} "
                    f"{start}~{end} adjustflag={adjustflag}: {e}"
                )
                return
            except sqlite3.OperationalError as e:
                last_err = e
                if "locked" not in str(e).lower():
                    raise
                logger.debug(f"写入 {ticker} 遇到数据库锁，{delay:.1f}s 后重试 ({attempt + 1}/8)")
                time.sleep(delay)
                delay = min(delay * 2, 2.0)
        raise sqlite3.OperationalError(f"写入 {ticker} 多次遇到数据库锁: {last_err}")

    def _set_kline(
        self,
        conn: sqlite3.Connection,
        ticker: str,
        start: str,
        end: str,
        freq: str,
        raw_bytes: bytes,
        data_hash: str,
        ttl: float,
        adjustflag: str,
    ) -> None:
        # 查找所有与新区间有重叠或相邻的记录（包括端点相接的情况）
        rows = conn.execute(
            "SELECT rowid, data FROM kline_cache "
            "WHERE ticker=? AND freq=? AND adjustflag=? "
            "AND end > ? AND start < ?",  # 相邻或重叠：现有end > 新start 且 现有start < 新end
            (ticker, freq, adjustflag, start, end),
        ).fetchall()

        if rows:
            # 合并所有重叠记录的数据
            all_dfs: list[pd.DataFrame] = []
            corrupt_rowids: list[int] = []
            for rowid, old_data in rows:
                try:
                    all_dfs.append(pd.read_pickle(BytesIO(old_data)))
                except (
                    pickle.UnpicklingError,
                    EOFError,
                    AttributeError,
                    ImportError,
                    ModuleNotFoundError,
                    TypeError,
                    ValueError,
                    OSError,
                ) as e:
                    corrupt_rowids.append(rowid)
                    logger.error(
                        f"❌ 缓存数据损坏，将移除该段 ticker={ticker} rowid={rowid}: {e}"
                    )
            all_dfs.append(pd.read_pickle(BytesIO(raw_bytes)))
            if not all_dfs:
                logger.error(f"❌ 无可用缓存数据可合并，跳过写入 ticker={ticker}")
                return
            # 统一 timestamps 为 datetime，防止 str 与 datetime64 混型导致排序崩溃
            # format="mixed" 支持异构字符串（"2020-01-02" 与 "2020-01-02 00:00:00"）并存
            for i, df in enumerate(all_dfs):
                if "timestamps" in df.columns and not pd.api.types.is_datetime64_any_dtype(
                    df["timestamps"]
                ):
                    all_dfs[i] = df.assign(
                        timestamps=pd.to_datetime(df["timestamps"], format="mixed")
                    )
            merged = (
                pd.concat(all_dfs)
                .drop_duplicates(subset=["timestamps"], keep="last")
                .sort_values("timestamps")
            )
            if merged.empty or pd.isna(merged["timestamps"].min()):
                logger.error(f"❌ 合并后无有效数据（timestamps 为空），跳过写入 ticker={ticker}")
                return
            # 合并是多源/多时点复权口径混入的入口：写入前统一重标定，
            # 避免脏数据固化到缓存并被所有下游筛选复用。
            if adjustflag == "1":
                repaired, repair_report = repair_kline(merged, ticker)
                if repaired is not None:
                    merged = repaired
                if repair_report.changed:
                    logger.debug(
                        f"{ticker} 写入前修复复权污染：删除占位符 "
                        f"{repair_report.removed_flat_rows} 行，重标定 "
                        f"{repair_report.rescaled_rows} 行"
                    )
                merged_audit = audit_kline(merged, ticker)
                if merged_audit.severe:
                    logger.warning(
                        f"⚠️  {ticker} 合并后 K 线体检仍异常（{merged_audit.describe()}）"
                    )
            merged_buf = BytesIO()
            merged.to_pickle(merged_buf)
            merged_buf.seek(0)
            merged_bytes = merged_buf.read()
            merged_hash = _compute_data_hash(merged_bytes)

            # 删除重叠记录
            conn.executemany(
                "DELETE FROM kline_cache WHERE rowid=?",
                [(r[0],) for r in rows],
            )
            # 插入合并后记录
            conn.execute(
                "INSERT INTO kline_cache "
                "(ticker, start, end, freq, adjustflag, ttl, data, data_hash, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ticker,
                    merged["timestamps"].min().strftime("%Y-%m-%d"),
                    merged["timestamps"].max().strftime("%Y-%m-%d"),
                    freq,
                    adjustflag,
                    ttl,
                    merged_bytes,
                    merged_hash,
                    time.time(),
                ),
            )
        else:
            # 无重叠，直接插入
            conn.execute(
                "INSERT INTO kline_cache "
                "(ticker, start, end, freq, adjustflag, ttl, data, data_hash, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ticker, start, end, freq, adjustflag, ttl, raw_bytes, data_hash, time.time()),
            )

    def warm_history(self, ticker: str, end_date: str, lookback_days: int = 730) -> tuple[int, int]:
        """预热 K 线缓存：拉取历史数据，全部以永久缓存写入。"""
        from trade_krono_cli.data import fetch_kline

        end = datetime.strptime(end_date, "%Y-%m-%d")
        start = end - timedelta(days=lookback_days)
        start_s = start.strftime("%Y-%m-%d")

        logger.info(f"🔥 预热 K 线缓存: {ticker} {start_s}~{end_date}（全部永久缓存）")
        df = fetch_kline(ticker, start_s, end_date, frequency="d", adjustflag="1", use_cache=True)
        if df is None or len(df) == 0:
            return 0, 0

        fetched = len(df)
        seg_start = df["timestamps"].iloc[0].strftime("%Y-%m-%d")
        seg_end = df["timestamps"].iloc[-1].strftime("%Y-%m-%d")
        self.set_kline(ticker, seg_start, seg_end, "d", df, ttl=KLINE_HISTORICAL_TTL)
        logger.debug(f"  📦 永久缓存: {ticker} {seg_start}~{seg_end}")

        logger.info(f"✅ K 线缓存预热完成: {ticker} {fetched}行 → 1段（永久）")
        return fetched, 1

    def get_cached_date_range(
        self,
        ticker: str,
        freq: str = "d",
        adjustflag: str = "1",
    ) -> tuple[str, str] | None:
        """查询某只股票的已有 K 线缓存覆盖的日期范围。"""
        rows = self._cache._query_all(
            "SELECT start, end, created, ttl FROM kline_cache WHERE ticker=? AND freq=? AND adjustflag=?",
            (ticker, freq, adjustflag),
        )

        if not rows:
            return None

        now = time.time()
        valid: list[tuple[str, str]] = []
        for start_s, end_s, created, ttl in rows:
            if ttl >= 0 and (ttl > 0 and now - created > ttl):
                continue
            valid.append((start_s, end_s))

        if not valid:
            return None

        valid_sorted = sorted(valid, key=lambda r: r[0])
        merged: list[tuple[str, str]] = [valid_sorted[0]]
        for s, e in valid_sorted[1:]:
            if s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        return (merged[0][0], merged[-1][1])
