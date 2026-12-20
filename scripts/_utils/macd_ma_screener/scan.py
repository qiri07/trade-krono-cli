"""scripts._utils.macd_ma_screener.scan — 全市场 MACD+均线技术面扫描。"""

from __future__ import annotations

import pickle
from collections import defaultdict
from pathlib import Path

import pandas as pd
from loguru import logger

from scripts._utils import (
    ST_NAME_KEYWORDS_MINIMAL,
    get_sqlite_conn,
    is_etf_ticker,
    is_st_name,
    normalize_ticker_key,
)
from scripts._utils.ticker import (
    is_convertible_bond_ticker,
    is_index_ticker,
    market_key,
    market_scope,
)
from scripts.indicators import calc_ma as _indicators_calc_ma

from .indicators import calc_macd_dif


def _scan_all(
    db_path: Path,
    st_set: set[str],
    name_map: dict[str, str],
    date_str: str,
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """全市场扫描：MA5>MA13 + MACD>0 + 剔 ST（以 date_str 为基准日）。

    K 线按 ``date_str`` 截断（仅保留 <= date_str 的 K 线），保证 MA/MACD
    判定都基于 ``date_str`` 当天而非缓存最后日期。涨停股保留（不剔除）。

    Returns
    -------
    (技术面通过的候选列表, 各剔除项计数)
    """
    conn = get_sqlite_conn(db_path)
    rows = conn.execute(
        "SELECT ticker, data FROM kline_cache WHERE ticker NOT LIKE 'bj.%' AND ticker NOT LIKE 'hk.%'"
    ).fetchall()
    conn.close()
    # 对同一 ticker 只保留一条记录（保留 K 线数据最长的，避免重复记录导致同一股票被扫描多次）
    best_by_ticker: dict[str, tuple[bytes, int]] = {}
    for tk, data in rows:
        cur_len = len(data)
        if tk not in best_by_ticker or cur_len > best_by_ticker[tk][1]:
            best_by_ticker[tk] = (data, cur_len)
    rows = [(tk, d) for tk, (d, _) in best_by_ticker.items()]
    # 今日流程 MARKET=a 时剔除 ETF/指数/转债，仅保留纯 A 股股票
    scope = market_scope()
    if scope is not None:
        rows = [
            (t, d)
            for t, d in rows
            if market_key(t) in scope
            and not is_etf_ticker(t)
            and not is_index_ticker(t)
            and not is_convertible_bond_ticker(t)
        ]

    results: list[dict[str, object]] = []
    skipped: dict[str, int] = defaultdict(int)
    for tk, data in rows:
        # 归一化 ticker（缓存里可能混有裸代码，统一成 sh./sz. 前缀形式）
        tk = normalize_ticker_key(tk)
        try:
            df = pickle.loads(data)
        except Exception as e:
            logger.warning(f"缓存 K 线反序列化失败 {tk}，已跳过: {e}")
            continue
        if df is None or not isinstance(df, pd.DataFrame) or len(df) < 35:
            skipped["short_history"] += 1
            continue
        bare = tk.split(".")[-1]
        if is_etf_ticker(tk):
            skipped["etf"] += 1
            continue
        df = df.copy()
        if not pd.api.types.is_datetime64_any_dtype(df["timestamps"]):
            df["timestamps"] = pd.to_datetime(df["timestamps"], errors="coerce")
        else:
            df["timestamps"] = pd.to_datetime(df["timestamps"])
        df = df.set_index("timestamps").sort_index()
        # 按 --date 截断：仅保留 date_str 当天及之前的 K 线
        if not df.index.empty:
            last_dt = df.index.max()
            if last_dt is not None and last_dt > pd.Timestamp(date_str):
                df = df[df.index <= pd.Timestamp(date_str)]
        close = df["close"].astype(float)
        if len(close) < 35 or close.isna().any() or (close <= 0).any():
            skipped["bad_close"] += 1
            continue

        # 1) 日 MA5 > MA13
        ma5 = float(_indicators_calc_ma(close, 5).iloc[-1])
        ma13 = float(_indicators_calc_ma(close, 13).iloc[-1])
        if not (ma5 > ma13):
            skipped["ma5_not_gt_ma13"] += 1
            continue

        # 2) MACD DIF > 0
        macd_val = calc_macd_dif(close)
        if macd_val is None or macd_val <= 0:
            skipped["macd_below_zero"] += 1
            continue

        # 3) 剔除 ST（元数据标记 or 名称关键词）
        if tk in st_set:
            skipped["st"] += 1
            continue
        name = name_map.get(bare, "")
        if is_st_name(name, ST_NAME_KEYWORDS_MINIMAL):
            skipped["st"] += 1
            continue

        # 4) 保留涨停股：仅计算当日涨跌幅用于展示，不做剔除
        chg = (close.iloc[-1] / close.iloc[-2] - 1) * 100

        is_hk = tk.startswith("hk.")
        results.append(
            {
                "ticker": tk,
                "name": name,
                "close": round(float(close.iloc[-1]), 2),
                "ma5": round(ma5, 2),
                "ma13": round(ma13, 2),
                "macd": round(macd_val, 4),
                "daily_chg_pct": round(chg, 2),
                "is_hk": is_hk,
            }
        )
    return results, dict(skipped)
