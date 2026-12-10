"""scripts._utils.czsc_universe_signal_scan.convert — DB → parquet 增量转换。"""

from __future__ import annotations

import pickle

import pandas as pd

from scripts._utils import CACHE_DB, get_sqlite_conn

from .constants import BARS_DIR


def ensure_dirs() -> None:
    """确保输出目录存在。"""
    BARS_DIR.mkdir(parents=True, exist_ok=True)


def get_latest_bar_date(ticker: str) -> str | None:
    """读取 parquet 获取最后交易日（YYYY-MM-DD）。"""
    path = BARS_DIR / f"{ticker}.parquet"
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path, columns=["dt"])
        return str(df["dt"].max().date())
    except Exception as e:  # 单只文件损坏不应中断全量转换
        from loguru import logger

        logger.warning(f"⚠️  读取 {path} 失败: {e}")
        return None


def get_db_latest_date(ticker: str) -> str | None:
    """读取 DB 获取最后交易日。"""
    try:
        con = get_sqlite_conn(CACHE_DB, readonly=True)
        row = con.execute(
            "select end from kline_cache where ticker=? and freq='d'", (ticker,)
        ).fetchone()
        con.close()
        return row[0] if row else None
    except Exception as e:  # 单只查询失败不应中断全量转换
        from loguru import logger

        logger.warning(f"⚠️  查询 {ticker} 最新日期失败: {e}")
        return None


def _db_row_to_parquet_df(blob: bytes) -> pd.DataFrame | None:
    """把 DB 中的 pickle blob 转为 czsc 标准 parquet DataFrame。"""
    df = pickle.loads(blob)
    ts = df["timestamps"]
    if ts.dtype == object or str(ts.dtype).startswith("str"):
        ts = pd.to_datetime(ts, format="mixed")
    out = pd.DataFrame(
        {
            "dt": pd.to_datetime(ts).astype("datetime64[ns]"),
            "symbol": "",  # 由调用方填充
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
    return out if not out.empty else None


def db_to_parquet_incremental() -> tuple[int, int]:
    """
    增量转换：只转换 DB 中 end > parquet 最后日期的标的。

    只导出 sh./sz. 的标的，排除 bj.（北交所）、hk.（港股）和 ETF
    （沪市 5x、深市 159/156/158）。

    Returns
    -------
    tuple[int, int]
        (新转换数, 跳过数)
    """
    con = get_sqlite_conn(CACHE_DB, readonly=True)
    cur = con.cursor()
    rows = cur.execute(
        "select ticker, data from kline_cache where freq='d' "
        "and (ticker like ? or ticker like ?) "
        "and ticker not like ? and ticker not like ? and ticker not like ? and ticker not like ?",
        ("sh.%", "sz.%", "sh.5%", "sz.159%", "sz.156%", "sz.158%"),
    ).fetchall()
    con.close()

    converted = skipped = 0
    for ticker, blob in rows:
        db_end = get_db_latest_date(ticker)
        bar_end = get_latest_bar_date(ticker)
        if bar_end and db_end and db_end <= bar_end:
            skipped += 1
            continue

        out = _db_row_to_parquet_df(blob)
        if out is None:
            skipped += 1
            continue
        out["symbol"] = ticker
        out.to_parquet(BARS_DIR / f"{ticker}.parquet", index=False)
        converted += 1
    return converted, skipped
