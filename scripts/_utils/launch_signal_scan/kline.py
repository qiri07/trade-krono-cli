"""scripts._utils.launch_signal_scan.kline — K 线缓存读取与复权清洗。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

from scripts._utils.kline_share import get_kline_cached
from trade_krono_cli.kline_quality import repair_kline_df


def _ticker_to_code6(ticker: str) -> str:
    """把带前缀 ticker 转为 6 位裸代码，如 sh.600519 -> 600519。"""
    return ticker.split(".")[-1]


def _load_kline_from_cache(ticker: str, db_path: Path) -> pd.DataFrame | None:
    """从 pipeline_cache.db 读取单只股票的全部日线 K 线（DataFrame）。

    复用 scripts._utils.kline_share.get_kline_cached 的进程内缓存，
    避免逐只重复的 SQLite 查询与 pickle 反序列化。

    Parameters
    ----------
    ticker : str
        带前缀 ticker，如 sh.600519。
    db_path : Path
        pipeline_cache.db 路径。

    Returns:
        按 timestamps 升序排列的 K 线 DataFrame，含 close/high/low/volume 列；
        读取失败或无数据时返回 None。
    """
    df = get_kline_cached(ticker, str(db_path))
    if df is None or df.empty:
        return None
    required = {"close", "high", "low", "volume"}
    if not required.issubset(set(df.columns)):
        return None
    # 使用前清洗复权口径混入，避免假高低点触发/淹没启动信号。
    return repair_kline_df(df, ticker)
