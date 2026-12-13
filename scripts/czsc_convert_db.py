#!/usr/bin/env python3
"""
DB → parquet 转换脚本（必须在 trade-krono-cli venv 运行，pandas 3.x 兼容 pickle）

用法：python scripts/czsc_convert_db.py
"""

from __future__ import annotations

import pickle
from pathlib import Path

import pandas as pd
from loguru import logger

from scripts._utils import CACHE_DB, get_sqlite_conn
from scripts._utils.czsc_universe_signal_scan.constants import INIT_N

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BARS_DIR = PROJECT_ROOT / "outputs/czsc_bars"
VALID_PREFIXES = ("sh.", "sz.", "bj.")
MIN_BARS = 60


def main() -> int:
    BARS_DIR.mkdir(parents=True, exist_ok=True)

    con = get_sqlite_conn(CACHE_DB, readonly=True)
    cur = con.cursor()
    rows = cur.execute(
        "select ticker, data from kline_cache where freq='d' and (ticker like ? or ticker like ? or ticker like ?)",
        (f"{VALID_PREFIXES[0]}%", f"{VALID_PREFIXES[1]}%", f"{VALID_PREFIXES[2]}%"),
    ).fetchall()
    con.close()

    print(f"[db] freq=d 记录 {len(rows)} 条", flush=True)

    converted = skipped = 0
    for ticker, blob in rows:
        out_path = BARS_DIR / f"{ticker}.parquet"
        df_blob = None  # 每只票重置，避免沿用上一只票的 blob 写错 parquet
        # 增量检查：若 parquet 已存在，仅在 DB end > parquet 最大日期时重新导出
        try:
            df_existing = pd.read_parquet(out_path, columns=["dt"])
            if len(df_existing) > 0:
                parquet_max = pd.to_datetime(df_existing["dt"]).max()
                df_blob = pickle.loads(blob)
                ts = df_blob["timestamps"]
                if ts.dtype == object or str(ts.dtype).startswith("str"):
                    ts = pd.to_datetime(ts, format="mixed")
                db_end = ts.max()
                if pd.Timestamp(db_end) <= parquet_max:
                    skipped += 1
                    continue
        except Exception as e:
            logger.warning(f"⚠️  跳过 {ticker}: 读取缓存失败 - {e}")
            pass

        df = df_blob if df_blob is not None else pickle.loads(blob)
        if len(df) < MIN_BARS:
            skipped += 1
            continue

        ts = df["timestamps"]
        if ts.dtype == object or str(ts.dtype).startswith("str"):
            ts = pd.to_datetime(ts, format="mixed")

        out = pd.DataFrame(
            {
                "dt": pd.to_datetime(ts).astype("datetime64[ns]"),
                "symbol": ticker,
                "open": df["open"].astype("float64"),
                "close": df["close"].astype("float64"),
                "high": df["high"].astype("float64"),
                "low": df["low"].astype("float64"),
                "vol": df["volume"].astype("float64"),
                "amount": df["amount"].astype("float64"),
            }
        )
        out = out.dropna(subset=["open", "close", "high", "low", "vol", "amount"])
        out = out.sort_values("dt", kind="stable").drop_duplicates("dt", keep="last").reset_index(drop=True)
        if out.empty:
            skipped += 1
            continue

        # 仅保留最近 INIT_N 根日线用于 czsc 信号计算，更早的历史对笔/均线/三买信号无影响，
        # 可减少 parquet 体积和后续全市场扫描的读取开销。
        keep = INIT_N + 50
        if len(out) > keep:
            out = out.tail(keep).reset_index(drop=True)

        out.to_parquet(out_path, index=False)
        converted += 1

        if converted % 1000 == 0:
            print(f"  ... 已转换 {converted} 只", flush=True)

    print(f"Converted: {converted}, Skipped: {skipped}", flush=True)
    return 0


if __name__ == "__main__":
    import os
    import sys

    rc = main()
    # pyarrow/多线程 C++ 运行时在解释器退出阶段偶发 terminate 崩溃（非脚本错误），
    # 用 os._exit 跳过 atexit/析构，避免把成功产物误判为失败（回归：2026-11-12）。
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)

