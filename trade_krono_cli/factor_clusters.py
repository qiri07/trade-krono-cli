"""因子簇正交化与加权共振模块。

将 10 条选股线重组为 4 个正交因子簇：
- value_quality: 价值/质量因子
- trend_momentum: 趋势动量因子
- structure: 结构形态因子
- capital_flow: 资金/筹码因子

每簇内取最强信号，跨簇加权共振，替代简单的交集计数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, cast


class FactorCluster(str, Enum):
    """四大正交因子簇。"""

    VALUE_QUALITY = "value_quality"      # 价值/质量：基本面估值、财务质量、安全边际
    TREND_MOMENTUM = "trend_momentum"    # 趋势动量：均线、MACD、多周期共振
    STRUCTURE = "structure"              # 结构形态：缠论、形态突破、底部特征
    CAPITAL_FLOW = "capital_flow"        # 资金筹码：盘中触发、成交量、主力资金


# ── 因子簇权重配置（基准权重，市场状态会动态调整）───────────────────────────────
BASE_CLUSTER_WEIGHTS: dict[FactorCluster, float] = {
    FactorCluster.VALUE_QUALITY: 0.30,
    FactorCluster.TREND_MOMENTUM: 0.25,
    FactorCluster.STRUCTURE: 0.25,
    FactorCluster.CAPITAL_FLOW: 0.20,
}

# 市场状态下的动态权重调整
MARKET_STATE_WEIGHTS: dict[str, dict[FactorCluster, float]] = {
    "BULL": {          # 牛市：趋势为王，价值次之
        FactorCluster.VALUE_QUALITY: 0.20,
        FactorCluster.TREND_MOMENTUM: 0.40,
        FactorCluster.STRUCTURE: 0.20,
        FactorCluster.CAPITAL_FLOW: 0.20,
    },
    "BEAR": {          # 熊市：价值/质量为盾，结构寻底
        FactorCluster.VALUE_QUALITY: 0.50,
        FactorCluster.TREND_MOMENTUM: 0.10,
        FactorCluster.STRUCTURE: 0.20,
        FactorCluster.CAPITAL_FLOW: 0.20,
    },
    "SIDEWAYS": {      # 震荡市：均衡配置
        FactorCluster.VALUE_QUALITY: 0.30,
        FactorCluster.TREND_MOMENTUM: 0.25,
        FactorCluster.STRUCTURE: 0.25,
        FactorCluster.CAPITAL_FLOW: 0.20,
    },
}

# ── 各簇包含的选股线来源映射────────────────────────────────────────────────────
CLUSTER_SOURCES: dict[FactorCluster, list[str]] = {
    FactorCluster.VALUE_QUALITY: ["whitelist", "six_dim"],           # 巴菲特/白名单、六维选股
    FactorCluster.TREND_MOMENTUM: ["resonance", "double_ma", "macd_ma", "multi_head"],  # 三线共振、双均线、MACD均线、多头排列
    FactorCluster.STRUCTURE: ["czsc_bi_ma", "czsc_third_buy", "fivemust"],              # 缠论笔向上、缠论三买、五必
    FactorCluster.CAPITAL_FLOW: ["intraday"],                        # 盘中扫描（后续可扩展：资金流向、北向、融资融券）
}

# 反向映射：来源 -> 簇
SOURCE_TO_CLUSTER: dict[str, FactorCluster] = {}
for cluster, sources in CLUSTER_SOURCES.items():
    for src in sources:
        SOURCE_TO_CLUSTER[src] = cluster


@dataclass
class ClusterScore:
    """单簇得分详情。"""
    cluster: FactorCluster
    weight: float
    hit_sources: list[str] = field(default_factory=list)
    hit_count: int = 0
    max_possible: int = 0
    raw_score: float = 0.0          # 0-1 归一化
    weighted_score: float = 0.0     # 权重后得分


@dataclass
class ResonanceResult:
    """多因子共振结果。"""
    ticker: str
    cluster_scores: dict[FactorCluster, ClusterScore]
    total_weighted_score: float     # 0-1
    cross_cluster_bonus: float      # 跨簇共振加成
    final_score: float              # 最终综合分
    market_state: str
    hit_sources: list[str] = field(default_factory=list)
    hit_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "total_weighted_score": round(self.total_weighted_score, 4),
            "cross_cluster_bonus": round(self.cross_cluster_bonus, 4),
            "final_score": round(self.final_score, 4),
            "market_state": self.market_state,
            "hit_sources": self.hit_sources,
            "hit_count": self.hit_count,
            "cluster_details": {
                c.value: {
                    "weight": s.weight,
                    "hit_sources": s.hit_sources,
                    "hit_count": s.hit_count,
                    "max_possible": s.max_possible,
                    "raw_score": round(s.raw_score, 4),
                    "weighted_score": round(s.weighted_score, 4),
                }
                for c, s in self.cluster_scores.items()
            },
        }


def get_cluster_weights(market_state: str) -> dict[FactorCluster, float]:
    """根据市场状态返回因子簇权重。"""
    return MARKET_STATE_WEIGHTS.get(market_state.upper(), BASE_CLUSTER_WEIGHTS)


def calculate_cluster_scores(
    ticker: str,
    hit_sources: list[str],
    market_state: str = "SIDEWAYS",
) -> tuple[dict[FactorCluster, ClusterScore], float, float]:
    """
    计算某只股票在各因子簇上的得分。

    Returns:
        (cluster_scores, total_weighted_score, cross_cluster_bonus)
    """
    weights = get_cluster_weights(market_state)
    cluster_scores: dict[FactorCluster, ClusterScore] = {}

    # 统计每簇命中的来源
    hits_by_cluster: dict[FactorCluster, list[str]] = {c: [] for c in FactorCluster}
    for src in hit_sources:
        cluster = SOURCE_TO_CLUSTER.get(src)
        if cluster:
            hits_by_cluster[cluster].append(src)

    # 计算各簇得分
    total_weighted = 0.0
    active_clusters = 0

    for cluster in FactorCluster:
        weight = weights[cluster]
        max_sources = len(CLUSTER_SOURCES.get(cluster, []))
        hit_srcs = hits_by_cluster[cluster]
        hit_cnt = len(hit_srcs)

        raw = hit_cnt / max_sources if max_sources > 0 else 0.0

        weighted = raw * weight
        total_weighted += weighted

        if hit_cnt > 0:
            active_clusters += 1

        cluster_scores[cluster] = ClusterScore(
            cluster=cluster,
            weight=weight,
            hit_sources=hit_srcs,
            hit_count=hit_cnt,
            max_possible=max_sources,
            raw_score=raw,
            weighted_score=weighted,
        )

    # 跨簇共振加成：≥2 个簇命中时给予额外加分
    # 2簇 +0.05, 3簇 +0.10, 4簇 +0.15
    cross_bonus = 0.0
    if active_clusters >= 2:
        cross_bonus = min(0.05 * (active_clusters - 1), 0.15)

    return cluster_scores, total_weighted, cross_bonus


def build_resonance_result(
    ticker: str,
    hit_sources: list[str],
    market_state: str = "SIDEWAYS",
) -> ResonanceResult:
    """构建完整的共振结果对象。"""
    cluster_scores, total_weighted, cross_bonus = calculate_cluster_scores(
        ticker, hit_sources, market_state
    )
    final_score = min(total_weighted + cross_bonus, 1.0)

    return ResonanceResult(
        ticker=ticker,
        cluster_scores=cluster_scores,
        total_weighted_score=total_weighted,
        cross_cluster_bonus=cross_bonus,
        final_score=final_score,
        market_state=market_state,
        hit_sources=hit_sources,
        hit_count=len(hit_sources),
    )


def filter_by_resonance(
    candidates: list[dict[str, Any]],
    min_final_score: float = 0.25,      # 综合分阈值
    min_active_clusters: int = 2,       # 至少命中簇数
    market_state: str = "SIDEWAYS",
) -> list[dict[str, Any]]:
    """
    按共振结果过滤候选股票。

    Args:
        candidates: 候选列表，每项需包含 'code'/'ticker' 和 'hit_sources'/'sources'
        min_final_score: 最低综合分
        min_active_clusters: 最少命中簇数
        market_state: 当前市场状态

    Returns:
        过滤并按 final_score 降序排序后的候选列表
    """
    filtered = []
    for c in candidates:
        # 兼容不同字段名
        ticker = c.get("code") or c.get("ticker") or ""
        hit_sources = c.get("hit_sources") or c.get("sources") or []

        if not ticker or not hit_sources:
            continue

        result = build_resonance_result(ticker, hit_sources, market_state)

        # 统计活跃簇数
        active = sum(1 for s in result.cluster_scores.values() if s.hit_count > 0)

        if result.final_score >= min_final_score and active >= min_active_clusters:
            c["resonance_result"] = result.to_dict()
            c["final_score"] = result.final_score
            filtered.append(c)

    # 按综合分降序
    filtered.sort(key=lambda x: -x["final_score"])
    return filtered


# ── 便捷函数：兼容旧交集逻辑的迁移包装 ────────────────────────────────────────

def legacy_intersection_filter(
    source_sets: dict[str, set[str]],
    min_sources: int = 4,
) -> list[dict[str, Any]]:
    """
    兼容旧逻辑：简单的交集计数过滤。
    逐步迁移期间保留，新代码请使用 filter_by_resonance。
    """
    candidates = []
    all_tickers = set()
    for codes in source_sets.values():
        all_tickers.update(codes)

    for ticker in all_tickers:
        hit_sources = [src for src, codes in source_sets.items() if ticker in codes]
        if len(hit_sources) >= min_sources:
            candidates.append({
                "code": ticker,
                "hit_sources": hit_sources,
                "hit_count": len(hit_sources),
            })

    candidates.sort(key=lambda x: -cast("int", x["hit_count"]))
    return candidates
