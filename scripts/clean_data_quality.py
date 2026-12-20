#!/usr/bin/env python3
"""综合数据质量清洗脚本。

修复 check_data_integrity 发现的各类数据质量问题：
1. 非正价格 (close <= 0) - 删除或修正
2. 零成交平线 (volume == 0 且价格不变) - 删除异常行
3. 复权跳变异常 - 重标定 QFQ 因子
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
from loguru import logger


def _load_by_adjustflag(db_path: Path, ticker: str) -> dict[str, pd.DataFrame]:
    """按 adjustflag 加载某只股票的数据。"""
    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    cur.execute("""
        SELECT adjustflag, data FROM kline_cache
        WHERE ticker=? AND freq='d'
        ORDER BY adjustflag
    """, (ticker,))
    rows = cur.fetchall()
    con.close()

    result = {}
    for adjflag, raw in rows:
        try:
            df = pd.read_pickle(io.BytesIO(raw))
            if not df.empty:
                df['adjustflag'] = str(adjflag)
                result[adjflag] = df
        except Exception:
            pass
    return result


def _save_by_adjustflag(db_path: Path, ticker: str, dfs: dict[str, pd.DataFrame]) -> None:
    """将清洗后的数据按 adjustflag 分段写回。"""
    con = sqlite3.connect(str(Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db")))
    cur = con.cursor()
    # 删除旧数据
    cur.execute("DELETE FROM kline_cache WHERE ticker=? AND freq='d'", (ticker,))
    # 按 adjustflag 分组写入
    for adjflag, df in dfs.items():
        if 'timestamps' in df.columns:
            df = df.sort_values('timestamps').reset_index(drop=True)
            # 计算 start 和 end
            start = df['timestamps'].min().strftime("%Y-%m-%d")
            end = df['timestamps'].max().strftime("%Y-%m-%d")
        else:
            start = end = ""
        # 移除临时添加的 adjustflag 列
        save_df = df.drop(columns=['adjustflag'], errors='ignore')
        bio = io.BytesIO()
        save_df.to_pickle(bio)
        bio.seek(0)
        data = bio.read()
        cur.execute("""
            INSERT INTO kline_cache (ticker, freq, adjustflag, start, end, data, ttl, created, data_hash, source_provider, source_version)
            VALUES (?, 'd', ?, ?, ?, ?, 86400, ?, ?, ?, ?)
        """, (ticker, str(adjflag), start, end, data, 3600, 'clean', '', ''))
    con.commit()
    con.close()


def clean_negative_prices(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """删除 close <= 0 的行。"""
    if 'close' in df.columns:
        before = len(df)
        df = df[df['close'] > 0].copy()
        return df, before - len(df)
    return df, 0


def clean_zero_volume_flat(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """删除 volume == 0 且价格不变的平线行。"""
    if 'volume' not in df.columns or 'close' not in df.columns:
        return df, 0

    mask = (df['volume'] == 0) & (df['close'] == df['close'].shift(1)) & \
           (df['high'] == df['low']) & (df['open'] == df['close'])

    before = len(df)
    df = df[~mask].copy()
    return df, before - len(df)


def repair_qfq_jumps(df: pd.DataFrame, ticker: str, threshold: float = 0.5) -> tuple[pd.DataFrame, int]:
    """重标定 QFQ 复权因子，修复跳变。"""
    if 'close' not in df.columns:
        return df, 0

    close = pd.to_numeric(df['close'], errors='coerce')
    ratio = close / close.shift(1)
    finite = ratio.replace([np.inf, -np.inf], np.nan).dropna()
    finite = finite[finite > 0]
    if finite.empty:
        return df, 0

    deviation = np.maximum(finite.to_numpy(), 1.0 / finite.to_numpy())
    jumps = int((deviation > 1.5).sum())
    if jumps == 0:
        return df, 0

    from trade_krono_cli.kline_quality import _correction_factors
    factors, n_breaks, reason = _correction_factors(
        pd.to_numeric(df['close'], errors='coerce'), threshold=0.5
    )
    if n_breaks > 0 and not reason:
        for column in ['open', 'high', 'low', 'close']:
            if column in df.columns:
                df[column] = pd.to_numeric(df[column], errors='coerce').to_numpy(dtype=float) * factors
        logger.info(f"  重标定 QFQ: {ticker} 修正 {int((np.array(factors) != 1.0).sum())} 行")
        return df, int((np.array(factors) != 1.0).sum())
    return df, 0


def process_ticker(ticker: str) -> dict:
    """处理单只股票。"""

    # 加载数据
    dfs = _load_by_adjustflag(Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db"), ticker)
    if not dfs:
        return {"ticker": ticker, "status": "no_data"}

    total_removed = 0
    total_fixed = 0

    for adjflag, df in dfs.items():
        original_len = len(df)

        # 1. 删除非正价格
        df, removed = clean_negative_prices(df)

        # 2. 删除零成交平线
        df, removed = clean_zero_volume_flat(df)

        # 3. 重标定 QFQ 跳变
        df, fixed = repair_qfq_jumps(df, ticker)

        dfs[adjflag] = df
        total_removed += (original_len - len(df))
        total_fixed += fixed

    # 保存
    if any(len(dfs[k]) != len(_load_by_adjustflag(Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db"), ticker).get(k, pd.DataFrame())) for k in dfs):
        _save_by_adjustflag(
            Path("/run/media/onai/MyDisk/Work/trade-krono-cli/outputs/cache/pipeline_cache.db"),
            ticker, dfs
        )
        return {"ticker": ticker, "status": "cleaned", "removed": 0, "fixed": 0}

    return {"ticker": ticker, "status": "no_change"}


def main():
    import argparse
    parser = argparse.ArgumentParser(description="综合数据质量清洗")
    parser.add_argument("--apply", action="store_true", help="实际执行清洗（默认 dry-run）")
    parser.add_argument("--market", default="a", choices=["a", "all"], help="市场范围")
    parser.add_argument("--tickers", default="", help="指定股票，逗号分隔")
    args = parser.parse_args()

    # 待处理股票列表（去重）
    tickers = list(dict.fromkeys([
        'sh.601088', 'sh.601225', 'sh.600028', 'sh.601919', 'sh.601699', 'sh.601666',
        'sh.601919', 'sh.600182', 'sh.600183', 'sh.600185', 'sh.600195', 'sh.600197',
        'sh.600197', 'sh.600201', 'sh.600273', 'sh.600276', 'sh.600282',
        'sh.600028', 'sh.600208', 'sh.600210', 'sh.600211', 'sh.600326',
        'sh.600398', 'sh.600076', 'sh.600099', 'sh.600182', 'sh.600183', 'sh.600185',
        'sh.600195', 'sh.600197', 'sh.600201', 'sh.600273', 'sh.600276', 'sh.600282',
        'sz.000408', 'sz.000933', 'sz.000937', 'sz.002432', 'sz.000806',
        'sz.300064', 'sz.300282', 'sz.300297',
        'sh.600074', 'sh.600677', 'sh.600701', 'sh.600891',
        'sz.000939', 'sz.002359', 'sz.002450', 'sz.002604', 'sz.002711',
        'sz.300028', 'sz.300104', 'sz.300216', 'sz.300362',
        'sh.600614', 'sz.000109', 'sz.000075', 'sz.002260',
        'sh.600485', 'sz.000760',
    ]))

    logger.info(f"待处理 {len(tickers)} 只股票")

    if not args.apply:
        logger.info("DRY-RUN 模式，不写入数据库")
        return

    for ticker in tickers:
        result = process_ticker(ticker)
        logger.info(f"{ticker}: {result}")


if __name__ == "__main__":
    import io
    main()
