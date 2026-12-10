"""市场状态识别模块。

基于多维指标识别当前市场状态：BULL(牛市) / BEAR(熊市) / SIDEWAYS(震荡市)
用于动态调整因子簇权重、仓位上限、止损宽度等风控参数。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger

# 确保 scripts 包可被 import（trade-krono-cli CLI 入口点不会自动将项目根加入 sys.path）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import get_cache_db_path, get_sqlite_conn


class MarketState(str, Enum):
    """市场状态枚举。"""
    BULL = "BULL"           # 牛市：趋势向上、成交量放大、宽度向好
    BEAR = "BEAR"           # 熊市：趋势向下、成交量萎缩、宽度恶化
    SIDEWAYS = "SIDEWAYS"   # 震荡市：无明显趋势、区间波动


@dataclass
class MarketStateResult:
    """市场状态识别结果。"""
    state: MarketState
    confidence: float               # 0-1 置信度
    score: float                    # -1 到 1，负值偏熊，正值偏牛
    details: dict[str, Any]         # 各指标明细
    timestamp: str                  # 识别时间戳
    index_symbol: str = "sh.000001" # 参考指数（上证指数）

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "confidence": round(self.confidence, 4),
            "score": round(self.score, 4),
            "details": self.details,
            "timestamp": self.timestamp,
            "index_symbol": self.index_symbol,
        }


# ── 配置参数 ───────────────────────────────────────────────────────────────────
# 均线周期
MA_SHORT = 5
MA_MEDIUM = 20
MA_LONG = 60
MA_TREND = 120

# 判定阈值
BULL_THRESHOLD = 0.3      # 综合分 > 0.3 判定为牛市
BEAR_THRESHOLD = -0.3     # 综合分 < -0.3 判定为熊市

# 权重配置
INDICATOR_WEIGHTS = {
    "ma_trend": 0.25,      # 均线趋势（MA5/20/60/120 排列）
    "ma_slope": 0.15,      # 长期均线斜率（MA60/MA120）
    "breadth": 0.20,       # 市场宽度（涨跌家数比、上涨股票占比）
    "volume_trend": 0.15,  # 成交量趋势
    "volatility": 0.10,    # 波动率（低波动偏牛，高波动偏熊）
    "momentum": 0.15,      # 动量（指数近期涨跌幅）
}


def _load_index_klines(
    symbol: str = "sh.000001",
    days: int = 300,
    end_date: str | None = None,
) -> pd.DataFrame | None:
    """加载指数 K 线数据。"""
    if end_date is None:
        end_date = datetime.now().strftime("%Y-%m-%d")

    db_path = get_cache_db_path()
    conn = get_sqlite_conn(db_path)
    try:
        cur = conn.execute(
            "SELECT data FROM kline_cache WHERE ticker = ? AND end >= date(?, ?) ORDER BY end",
            (symbol, end_date, f"-{days} days"),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        return None

    # 合并所有日期的数据
    all_dfs = []
    for (blob,) in rows:
        try:
            df = pd.read_pickle(BytesIO(blob)) if isinstance(blob, bytes) else pd.read_pickle(blob)
            all_dfs.append(df)
        except Exception as e:
            logger.warning(f"读取 {symbol} K线失败: {e}")
            continue

    if not all_dfs:
        return None

    combined = pd.concat(all_dfs, ignore_index=True)
    if "timestamps" in combined.columns:
        combined["timestamps"] = pd.to_datetime(combined["timestamps"])
        combined = combined.sort_values("timestamps").reset_index(drop=True)

    return combined


def _calc_ma_trend_score(df: pd.DataFrame) -> float:
    """计算均线趋势得分（-1 到 1）。

    多头排列 MA5>MA20>MA60>MA120 → +1
    空头排列 MA5<MA20<MA60<MA120 → -1
    混合排列 → 介于两者之间
    """
    if len(df) < MA_TREND:
        return 0.0

    closes = df["close"].astype(float)
    ma5 = closes.rolling(MA_SHORT).mean().iloc[-1]
    ma20 = closes.rolling(MA_MEDIUM).mean().iloc[-1]
    ma60 = closes.rolling(MA_LONG).mean().iloc[-1]
    ma120 = closes.rolling(MA_TREND).mean().iloc[-1]

    # 判断排列
    bull = ma5 > ma20 > ma60 > ma120
    bear = ma5 < ma20 < ma60 < ma120

    if bull:
        return 1.0
    if bear:
        return -1.0

    # 部分排列：计算有序对比例
    mas = [ma5, ma20, ma60, ma120]
    ordered = 0
    total = 0
    for i in range(len(mas)):
        for j in range(i + 1, len(mas)):
            total += 1
            if mas[i] > mas[j]:
                ordered += 1

    # 0.5 为中性，向上偏正，向下偏负
    return (ordered / total - 0.5) * 2


def _calc_ma_slope_score(df: pd.DataFrame) -> float:
    """计算长期均线斜率得分（MA60, MA120 近 20 日斜率）。"""
    if len(df) < MA_TREND + 20:
        return 0.0

    closes = df["close"].astype(float)
    ma60 = closes.rolling(MA_LONG).mean()
    ma120 = closes.rolling(MA_TREND).mean()

    # 近 20 日斜率（线性回归斜率近似）
    def slope(series: pd.Series) -> float:
        y = series.iloc[-20:].values
        x = range(20)
        if len(y) < 2:
            return 0.0
        n = len(x)
        sum_x = sum(x)
        sum_y = sum(y)
        sum_xy = sum(x[i] * y[i] for i in range(n))
        sum_x2 = sum(x[i] * x[i] for i in range(n))
        denom = n * sum_x2 - sum_x * sum_x
        if denom == 0:
            return 0.0
        return (n * sum_xy - sum_x * sum_y) / denom

    s60 = slope(ma60)
    s120 = slope(ma120)

    # 归一化：斜率 / 当前值 * 10000 (bp)
    curr_ma60 = ma60.iloc[-1]
    curr_ma120 = ma120.iloc[-1]

    if curr_ma60 > 0 and curr_ma120 > 0:
        norm_slope = (s60 / curr_ma60 + s120 / curr_ma120) * 5000
        return max(-1.0, min(1.0, norm_slope))

    return 0.0


def _calc_breadth_score(df: pd.DataFrame, end_date: str) -> float:
    """计算市场宽度得分（需查询全市场涨跌家数）。

    简化版：使用指数成分股涨跌幅中位数代替。
    TODO: 接入全市场涨跌家数数据源。
    """
    # 这里暂用指数涨跌幅代替，实际应查询全市场股票涨跌家数
    # 涨跌幅 > 1% → +0.5, <-1% → -0.5
    if len(df) < 2:
        return 0.0

    chg = (df["close"].iloc[-1] / df["close"].iloc[-2] - 1) * 100
    return max(-1.0, min(1.0, chg / 3.0))  # 3% 对应满分


def _calc_volume_trend_score(df: pd.DataFrame) -> float:
    """计算成交量趋势得分（近 20 日量能是否放大）。"""
    if "volume" not in df.columns or len(df) < 60:
        return 0.0

    vol = df["volume"].astype(float)
    vol_20 = vol.iloc[-20:].mean()
    vol_60 = vol.iloc[-60:-20].mean()

    if vol_60 > 0:
        ratio = vol_20 / vol_60
        if ratio > 1.2:
            return 1.0
        elif ratio > 1.0:
            return 0.5
        elif ratio < 0.8:
            return -1.0
        elif ratio < 1.0:
            return -0.5
    return 0.0


def _calc_volatility_score(df: pd.DataFrame) -> float:
    """计算波动率得分（低波动偏牛，高波动偏熊）。"""
    if len(df) < 60:
        return 0.0

    closes = df["close"].astype(float)
    returns = closes.pct_change().dropna()
    vol_20 = returns.iloc[-20:].std()
    vol_60 = returns.iloc[-60:].std()

    if vol_60 > 0:
        ratio = vol_20 / vol_60
        # 近期波动 < 历史波动 → 偏牛 (+0.5)
        # 近期波动 > 历史波动 → 偏熊 (-0.5)
        if ratio < 0.8:
            return 0.5
        elif ratio > 1.2:
            return -0.5
    return 0.0


def _calc_momentum_score(df: pd.DataFrame) -> float:
    """计算动量得分（近 20/60 日涨跌幅）。"""
    if len(df) < 60:
        return 0.0

    closes = df["close"].astype(float)
    mom_20 = (closes.iloc[-1] / closes.iloc[-20] - 1) * 100
    mom_60 = (closes.iloc[-1] / closes.iloc[-60] - 1) * 100

    # 20日涨幅 > 5% → +1, < -5% → -1
    # 60日涨幅 > 15% → +1, < -15% → -1
    score_20 = max(-1.0, min(1.0, mom_20 / 5.0))
    score_60 = max(-1.0, min(1.0, mom_60 / 15.0))

    return (score_20 + score_60) / 2


def identify_market_state(
    symbol: str = "sh.000001",
    end_date: str | None = None,
    lookback_days: int = 300,
) -> MarketStateResult:
    """
    识别当前市场状态。

    Args:
        symbol: 参考指数代码（默认上证指数）
        end_date: 识别基准日期（默认今天）
        lookback_days: 回溯天数

    Returns:
        MarketStateResult 包含状态、置信度、得分及明细
    """
    if end_date is None:
        end_date = datetime.now().strftime("%Y-%m-%d")

    df = _load_index_klines(symbol, lookback_days, end_date)
    if df is None or len(df) < 60:
        return MarketStateResult(
            state=MarketState.SIDEWAYS,
            confidence=0.0,
            score=0.0,
            details={"error": "insufficient data"},
            timestamp=datetime.now().isoformat(),
            index_symbol=symbol,
        )

    # 计算各指标得分
    details: dict[str, Any] = {}
    weighted_score = 0.0

    # 1. 均线趋势
    ma_trend = _calc_ma_trend_score(df)
    details["ma_trend"] = round(ma_trend, 4)
    weighted_score += ma_trend * INDICATOR_WEIGHTS["ma_trend"]

    # 2. 均线斜率
    ma_slope = _calc_ma_slope_score(df)
    details["ma_slope"] = round(ma_slope, 4)
    weighted_score += ma_slope * INDICATOR_WEIGHTS["ma_slope"]

    # 3. 市场宽度
    breadth = _calc_breadth_score(df, end_date)
    details["breadth"] = round(breadth, 4)
    weighted_score += breadth * INDICATOR_WEIGHTS["breadth"]

    # 4. 成交量趋势
    vol_trend = _calc_volume_trend_score(df)
    details["volume_trend"] = round(vol_trend, 4)
    weighted_score += vol_trend * INDICATOR_WEIGHTS["volume_trend"]

    # 5. 波动率
    volatility = _calc_volatility_score(df)
    details["volatility"] = round(volatility, 4)
    weighted_score += volatility * INDICATOR_WEIGHTS["volatility"]

    # 6. 动量
    momentum = _calc_momentum_score(df)
    details["momentum"] = round(momentum, 4)
    weighted_score += momentum * INDICATOR_WEIGHTS["momentum"]

    # 归一化到 -1 ~ 1
    final_score = max(-1.0, min(1.0, weighted_score))

    # 判定状态
    if final_score >= BULL_THRESHOLD:
        state = MarketState.BULL
    elif final_score <= BEAR_THRESHOLD:
        state = MarketState.BEAR
    else:
        state = MarketState.SIDEWAYS

    # 置信度：距离阈值的相对距离
    if state == MarketState.BULL:
        confidence = min(1.0, (final_score - BULL_THRESHOLD) / (1.0 - BULL_THRESHOLD) + 0.5)
    elif state == MarketState.BEAR:
        confidence = min(1.0, (BEAR_THRESHOLD - final_score) / (BEAR_THRESHOLD + 1.0) + 0.5)
    else:
        # 震荡市：距离两个阈值的最小距离
        dist_bull = BULL_THRESHOLD - final_score
        dist_bear = final_score - BEAR_THRESHOLD
        confidence = min(1.0, min(dist_bull, dist_bear) / max(BULL_THRESHOLD, abs(BEAR_THRESHOLD)) + 0.3)

    details["weighted_score"] = round(weighted_score, 4)
    details["thresholds"] = {"bull": BULL_THRESHOLD, "bear": BEAR_THRESHOLD}

    return MarketStateResult(
        state=state,
        confidence=round(confidence, 4),
        score=round(final_score, 4),
        details=details,
        timestamp=datetime.now().isoformat(),
        index_symbol=symbol,
    )


def get_factor_weights_for_state(state: MarketState | str) -> dict[str, float]:
    """根据市场状态获取因子簇权重（供 factor_clusters 使用）。"""
    from trade_krono_cli.factor_clusters import get_cluster_weights

    state_str = state.value if isinstance(state, MarketState) else str(state)
    return {c.value: w for c, w in get_cluster_weights(state_str).items()}


def get_position_limit_for_state(state: MarketState | str) -> float:
    """根据市场状态获取建议最大仓位上限（0-1）。"""
    state_str = state.value if isinstance(state, MarketState) else str(state)
    limits = {
        "BULL": 0.95,
        "SIDEWAYS": 0.70,
        "BEAR": 0.40,
    }
    return limits.get(state_str, 0.60)


def get_stop_loss_multiplier_for_state(state: MarketState | str) -> float:
    """根据市场状态获取止损宽度倍数（ATR 倍数）。"""
    state_str = state.value if isinstance(state, MarketState) else str(state)
    multipliers = {
        "BULL": 1.5,      # 牛市宽止损，给趋势空间
        "SIDEWAYS": 2.0,  # 震荡市标准
        "BEAR": 1.0,      # 熊市紧止损
    }
    return multipliers.get(state_str, 2.0)

