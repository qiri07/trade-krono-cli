"""scripts.universe.kline — 单只股票日线指标计算。

职责：
- 统一 K 线时间列、升序排序、复权修复（_normalize_kline）
- 从日线计算过滤所需指标（compute_kline_metrics）
- 从 kline_cache 读取单只股票日线并计算指标（_read_kline_metrics）
- 计算行情滞后天数（_stale_days）
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from scripts._utils.kline_share import get_kline_cached
from trade_krono_cli.kline_quality import repair_kline_df


def _normalize_kline(df: pd.DataFrame) -> pd.DataFrame | None:
    """统一 K 线时间列并升序排序，缺列时返回 None。"""
    if df is None or df.empty:
        return None
    ts_col = "timestamps" if "timestamps" in df.columns else None
    if ts_col is None and "timestamp" in df.columns:
        ts_col = "timestamp"
    if ts_col is None or "close" not in df.columns:
        return None
    df = df.copy()
    df[ts_col] = pd.to_datetime(df[ts_col])
    df = df.sort_values(ts_col).reset_index(drop=True)
    if ts_col != "timestamps":
        df = df.rename(columns={ts_col: "timestamps"})
    # 使用前清洗：脏 K 线会直接扭曲停牌天数/低价/波动率等硬门槛判定。
    repaired = repair_kline_df(df)
    if repaired is None or repaired.empty:
        return None
    return repaired


def compute_kline_metrics(
    df: pd.DataFrame | None,
    date_str: str,
    *,
    min_rows: int = 1,
) -> dict[str, object]:
    """从单只股票日线计算过滤所需指标。

    Args:
        df: 日线 DataFrame（需含 ``timestamps``/``timestamp`` 与 ``close``）。
        date_str: 分析日期（YYYY-MM-DD），晚于该日期的行会被忽略。
        min_rows: 少于该行数时视为无有效数据。

    Returns:
        ``{"bars", "last_date", "close", "avg_amount_20d", "suspension_days_30d"}``。
    """
    out: dict[str, object] = {
        "bars": 0,
        "last_date": "",
        "close": None,
        "avg_amount_20d": None,
        "suspension_days_30d": 0,
    }
    kline = _normalize_kline(df)
    if kline is None:
        return out
    kline = kline.loc[kline["timestamps"] <= pd.Timestamp(date_str)]
    if len(kline) < min_rows:
        return out

    close = kline["close"].astype(float)
    out["bars"] = int(len(kline))
    out["last_date"] = kline["timestamps"].iloc[-1].strftime("%Y-%m-%d")
    out["close"] = float(close.iloc[-1])

    amount_col = "amount" if "amount" in kline.columns else None
    if amount_col is not None:
        amounts = kline[amount_col].astype(float)
    elif "volume" in kline.columns:
        # 无成交额列时用 收盘价 × 成交量 估算（与 a_stock_screen 口径一致）
        amounts = close * kline["volume"].astype(float)
    else:
        amounts = None
    if amounts is not None and len(amounts) > 0:
        out["avg_amount_20d"] = float(amounts.tail(20).mean())

    if "volume" in kline.columns:
        volumes = kline["volume"].astype(float).tail(30)
        out["suspension_days_30d"] = int((volumes <= 0).sum())

    return out


# compute_kline_metrics 只需尾部 30 根（avg_amount_20d / suspension_days_30d /
# last close）；60 覆盖次新判定（min_listing_bars=20），bars 语义对
# < 60 根的股票仍精确，>= 60 根只影响信息字段。
_TAIL_ROWS = 60


def _read_kline_metrics(
    ticker: str,
    db_path: str,
    date_str: str,
) -> dict[str, object]:
    """从 kline_cache 读取单只股票日线并计算指标（读取失败返回空指标）。

    复用 scripts._utils.kline_share.get_kline_cached 的进程内缓存，
    避免逐只重复的 SQLite 查询与 pickle 反序列化；tail_rows 限制返回行数，
    指标计算无需全量历史。
    """
    df = get_kline_cached(ticker, db_path, date_str, tail_rows=_TAIL_ROWS)
    return compute_kline_metrics(df, date_str)


def _stale_days(date_str: str, last_date: str) -> int:
    """最新 K 线距分析日期的自然日数（无数据返回极大值）。"""
    if not last_date:
        return 10**6
    try:
        delta = datetime.strptime(date_str, "%Y-%m-%d") - datetime.strptime(
            last_date, "%Y-%m-%d"
        )
    except ValueError:
        return 10**6
    return max(0, delta.days)
