"""K 线数据质量修复：清理复权体系混入造成的假跳变。

``kline_cache`` 由多段增量抓取合并而成，不同段可能来自不同数据源或不同复权口径：

* 停牌占位符被写成了后复权价（``volume == 0`` 且 O=H=L=C，但价格是相邻行的数倍）；
* 增量抓取的整段数据是另一套复权价（成交量正常，但整段被放大/缩小数倍）；
* 减法复权（价格 - 累计分红）与乘法复权混排，极端情况下出现非正价格。

上述污染会在相邻交易日制造 50% 以上的假跳变，使「3 年价格分位」「20 日波动率」
「近 20 日最高价」等基于价格区间/涨跌幅的规则完全失真——例如 2026-04-22/23
两行 104.41 的伪造价，会把 sh.600323 的真实历史最高位伪装成 21.8% 的「历史低位」。

本模块提供纯函数 :func:`repair_kline`：

1. 删除 ``volume == 0`` 且 O=H=L=C 的停牌占位符（真实交易日不可能零成交平线）；
2. 以**行数最多的价格段**为基准重标定其余各段（不能用「最后一段」为基准——
   尾部也可能是脏段，例如 sh.600186 的 2026-11-23 起）；
3. 检测到非正价格（减法复权）、跳变幅度离谱或分段过多时放弃重标定，
   只做占位符清理，并在报告里给出原因。

成交量不参与重标定：复权只影响价格，不影响成交股数。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final

import numpy as np
import pandas as pd
from loguru import logger

PRICE_COLUMNS: Final[tuple[str, ...]] = ("open", "high", "low", "close")
"""参与复权重标定的价格列。"""

TIMESTAMP_COLUMNS: Final[tuple[str, ...]] = ("timestamps", "timestamp", "date")
"""K 线时间列候选名（不同数据源命名不一致）。"""

DEFAULT_BREAK_THRESHOLD: Final[float] = 0.5
"""相邻收盘价相对变化超过该阈值即判定为复权口径切换。

A 股单日涨跌幅上限为 30%（北交所），因此 50% 的阈值不会误伤真实涨跌停。
"""

MAX_SEGMENTS: Final[int] = 50
"""允许的最大价格段数；超过说明不是「少数几段口径混排」，放弃重标定。"""

MAX_BREAK_RATIO: Final[float] = 100.0
"""单日跳变倍数上限；超过视为数据损坏而非复权切换，放弃重标定。"""


@dataclass(frozen=True)
class KlineAudit:
    """K 线质量体检结果（只读，不修改数据）。

    用于「入库前」「使用前」「定时检查」三个环节的统一判据：
    任一计数非零即视为异常，其中 ``severe`` 为真表示必须处理后才可参与选股。
    """

    ticker: str = ""
    rows: int = 0
    start: str = ""
    end: str = ""
    duplicate_timestamps: int = 0
    """重复交易日行数。"""

    missing_columns: tuple[str, ...] = ()
    """缺失的必要列。"""

    non_positive_prices: int = 0
    """非正收盘价行数（乘法复权下不应出现）。"""

    jump_count: int = 0
    """相邻收盘价相对变化超过阈值的次数。"""

    max_jump_ratio: float = 1.0
    """最大相邻收盘价变化倍数。"""

    flat_placeholder_rows: int = 0
    """零成交且 O=H=L=C 的停牌占位行数。"""

    @property
    def has_issues(self) -> bool:
        """是否存在任何数据质量异常。"""
        return bool(
            self.duplicate_timestamps
            or self.missing_columns
            or self.non_positive_prices
            or self.jump_count
            or self.flat_placeholder_rows
        )

    @property
    def severe(self) -> bool:
        """是否存在会直接扭曲价格类指标的严重异常。"""
        return bool(
            self.missing_columns
            or self.non_positive_prices
            or self.jump_count
            or self.flat_placeholder_rows
        )

    def describe(self) -> str:
        """生成一行可读摘要。"""
        parts: list[str] = []
        if self.missing_columns:
            parts.append(f"缺列={','.join(self.missing_columns)}")
        if self.duplicate_timestamps:
            parts.append(f"重复日期={self.duplicate_timestamps}")
        if self.non_positive_prices:
            parts.append(f"非正价={self.non_positive_prices}")
        if self.jump_count:
            parts.append(f"跳变={self.jump_count}(最大{self.max_jump_ratio:.2f}x)")
        if self.flat_placeholder_rows:
            parts.append(f"零成交平线={self.flat_placeholder_rows}")
        return "；".join(parts) if parts else "正常"


@dataclass(frozen=True)
class KlineRepairReport:
    """一次 K 线修复的结果摘要。"""

    ticker: str = ""
    removed_flat_rows: int = 0
    """被删除的零成交平线占位行数。"""

    basis_breaks: int = 0
    """检测到的复权口径切换点数量。"""

    rescaled_rows: int = 0
    """被重标定价格的 K 线行数。"""

    skipped_reason: str = ""
    """放弃某项修复的原因；为空表示全部完成。"""

    @property
    def changed(self) -> bool:
        """是否实际改动了数据。"""
        return self.removed_flat_rows > 0 or self.rescaled_rows > 0


def _timestamp_column(df: pd.DataFrame) -> str | None:
    """返回 K 线时间列名；不存在时返回 None。"""
    for column in TIMESTAMP_COLUMNS:
        if column in df.columns:
            return column
    return None


def _flat_placeholder_mask(df: pd.DataFrame) -> pd.Series | None:
    """返回「零成交且 O=H=L=C」的停牌占位行掩码；列不足时返回 None。"""
    required = ("volume", *PRICE_COLUMNS)
    if not all(column in df.columns for column in required):
        return None
    volume = pd.to_numeric(df["volume"], errors="coerce")
    prices = {column: pd.to_numeric(df[column], errors="coerce") for column in PRICE_COLUMNS}
    flat = volume.eq(0)
    for column in PRICE_COLUMNS:
        flat &= prices[column].eq(prices["close"])
    return flat


def _drop_flat_placeholders(
    df: pd.DataFrame, ticker: str
) -> tuple[pd.DataFrame, int, str]:
    """删除 ``volume == 0`` 且 O=H=L=C 的停牌占位行。

    Returns:
        (清理后的 DataFrame, 删除行数, 放弃原因)
    """
    flat = _flat_placeholder_mask(df)
    if flat is None:
        return df, 0, ""

    flat_rows = int(flat.sum())
    if flat_rows == 0:
        return df, 0, ""
    if flat_rows * 2 >= len(df):
        logger.debug(f"{ticker} 零成交平线行 {flat_rows}/{len(df)}，疑似数据源异常，跳过清理")
        return df, 0, "零成交平线行占比过高"

    return df.loc[~flat].reset_index(drop=True), flat_rows, ""


def _correction_factors(
    close: pd.Series, threshold: float
) -> tuple[np.ndarray, int, str]:
    """计算逐行复权修正系数，使全序列统一到「行数最多」的价格段。

    Returns:
        (逐行修正系数, 检测到的跳变数, 放弃原因)
    """
    values = close.to_numpy(dtype=float)
    factors = np.ones(values.size, dtype=float)
    if values.size < 2:
        return factors, 0, ""
    if not np.isfinite(values).all():
        return factors, 0, "收盘价含缺失值"
    if (values <= 0).any():
        return factors, 0, "收盘价含非正值（减法复权）"

    ratio = np.ones_like(values)
    ratio[1:] = values[1:] / values[:-1]
    jump = np.zeros(values.size, dtype=bool)
    jump[1:] = (ratio[1:] > 1.0 + threshold) | (ratio[1:] < 1.0 - threshold)

    break_ratios = ratio[jump]
    n_breaks = int(break_ratios.size)
    if n_breaks == 0:
        return factors, 0, ""
    if break_ratios.max() > MAX_BREAK_RATIO or break_ratios.min() < 1.0 / MAX_BREAK_RATIO:
        return factors, n_breaks, "单日跳变倍数异常"

    segment = np.cumsum(jump)
    n_segments = int(segment[-1]) + 1
    if n_segments > MAX_SEGMENTS:
        return factors, n_breaks, f"价格段过多（{n_segments} 段）"

    # cumulative[i] = 第 i 段相对首段的复权因子
    cumulative = np.concatenate(([1.0], np.cumprod(break_ratios)))
    counts = np.bincount(segment, minlength=n_segments)
    anchor = int(np.flatnonzero(counts == counts.max())[-1])
    return cumulative[anchor] / cumulative[segment], n_breaks, ""


def repair_kline(
    df: pd.DataFrame | None,
    ticker: str = "",
    *,
    threshold: float = DEFAULT_BREAK_THRESHOLD,
) -> tuple[pd.DataFrame | None, KlineRepairReport]:
    """清洗单只股票的 K 线，返回 (修复后数据, 修复报告)。

    修复是幂等的：对已修复的数据再次调用不会继续改动。

    Args:
        df: 含 ``timestamps``/``open``/``high``/``low``/``close`` 的日线数据。
        ticker: 股票代码，仅用于日志与报告。
        threshold: 判定复权口径切换的单日涨跌幅阈值。

    Returns:
        (修复后的 DataFrame, :class:`KlineRepairReport`)；
        入参为空时原样返回。
    """
    report = KlineRepairReport(ticker=ticker)
    if df is None or df.empty:
        return df, report

    out = df.copy()
    ts_col = _timestamp_column(out)
    if ts_col is not None:
        out[ts_col] = pd.to_datetime(out[ts_col], errors="coerce")
        out = out.loc[out[ts_col].notna()].sort_values(ts_col, kind="stable")
    out = out.reset_index(drop=True)

    out, removed_rows, skip_reason = _drop_flat_placeholders(out, ticker)
    report = replace(report, removed_flat_rows=removed_rows, skipped_reason=skip_reason)
    if out.empty or "close" not in out.columns:
        return out, report

    factors, n_breaks, reason = _correction_factors(
        pd.to_numeric(out["close"], errors="coerce"), threshold
    )
    if reason:
        logger.debug(f"{ticker} 跳过复权重标定: {reason}")
        return out, replace(report, basis_breaks=n_breaks, skipped_reason=reason)
    if n_breaks == 0:
        return out, report

    for column in PRICE_COLUMNS:
        if column in out.columns:
            out[column] = pd.to_numeric(out[column], errors="coerce").to_numpy(
                dtype=float
            ) * factors

    rescaled_rows = int(np.count_nonzero(factors != 1.0))
    logger.debug(
        f"{ticker} 复权重标定: {n_breaks} 处跳变, {rescaled_rows} 行已归一到主段口径"
    )
    return out, replace(
        report,
        removed_flat_rows=removed_rows,
        basis_breaks=n_breaks,
        rescaled_rows=rescaled_rows,
    )


def repair_kline_df(
    df: pd.DataFrame | None,
    ticker: str = "",
    *,
    threshold: float = DEFAULT_BREAK_THRESHOLD,
) -> pd.DataFrame | None:
    """``repair_kline`` 的便捷封装：只要修复后的数据，忽略报告。"""
    repaired, _ = repair_kline(df, ticker, threshold=threshold)
    return repaired


def audit_kline(
    df: pd.DataFrame | None,
    ticker: str = "",
    *,
    threshold: float = DEFAULT_BREAK_THRESHOLD,
) -> KlineAudit:
    """体检单只股票的 K 线质量，不修改数据。

    供「入库前」「使用前」「定时检查」统一调用；价格类规则执行前应先确认
    ``audit.severe`` 为假，或先调用 :func:`repair_kline` 清洗。

    Args:
        df: 日线数据。
        ticker: 股票代码，仅用于报告。
        threshold: 判定假跳变的单日涨跌幅阈值。

    Returns:
        :class:`KlineAudit`；空输入返回空报告。
    """
    if df is None or df.empty:
        return KlineAudit(ticker=ticker)

    required: tuple[str, ...] = (*PRICE_COLUMNS, "volume")
    missing = tuple(column for column in required if column not in df.columns)

    ts_col = _timestamp_column(df)
    duplicate_timestamps = 0
    start = ""
    end = ""
    if ts_col is not None:
        timestamps = pd.to_datetime(df[ts_col], errors="coerce")
        duplicate_timestamps = int(timestamps.duplicated().sum())
        valid = timestamps.dropna()
        if not valid.empty:
            start = str(valid.min())[:10]
            end = str(valid.max())[:10]

    non_positive_prices = 0
    jump_count = 0
    max_jump_ratio = 1.0
    if "close" in df.columns:
        close = pd.to_numeric(df["close"], errors="coerce")
        non_positive_prices = int((close.dropna() <= 0).sum())
        ratio = close / close.shift(1)
        finite = ratio.replace([np.inf, -np.inf], np.nan).dropna()
        finite = finite[finite > 0]
        if not finite.empty:
            deviation = np.maximum(finite.to_numpy(), 1.0 / finite.to_numpy())
            jump_count = int((deviation > 1.0 + threshold).sum())
            max_jump_ratio = float(deviation.max())

    flat_mask = _flat_placeholder_mask(df)
    flat_placeholder_rows = int(flat_mask.sum()) if flat_mask is not None else 0

    return KlineAudit(
        ticker=ticker,
        rows=len(df),
        start=start,
        end=end,
        duplicate_timestamps=duplicate_timestamps,
        missing_columns=missing,
        non_positive_prices=non_positive_prices,
        jump_count=jump_count,
        max_jump_ratio=max_jump_ratio,
        flat_placeholder_rows=flat_placeholder_rows,
    )
