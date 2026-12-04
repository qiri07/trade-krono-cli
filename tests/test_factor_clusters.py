"""测试 trade_krono_cli.factor_clusters — 因子簇正交化与加权共振模块。

覆盖：
- FactorCluster 枚举值
- BASE_CLUSTER_WEIGHTS / MARKET_STATE_WEIGHTS 权重合法性
- CLUSTER_SOURCES / SOURCE_TO_CLUSTER 映射
- ClusterScore / ResonanceResult 数据类与 to_dict
- get_cluster_weights 按市场状态返回权重
- calculate_cluster_scores 各簇得分与跨簇加成
- build_resonance_result 构建共振结果
- filter_by_resonance 候选过滤与排序
- legacy_intersection_filter 旧交集逻辑兼容
"""

from __future__ import annotations

import pytest

from trade_krono_cli.factor_clusters import (
    BASE_CLUSTER_WEIGHTS,
    MARKET_STATE_WEIGHTS,
    SOURCE_TO_CLUSTER,
    ClusterScore,
    FactorCluster,
    ResonanceResult,
    build_resonance_result,
    calculate_cluster_scores,
    filter_by_resonance,
    get_cluster_weights,
    legacy_intersection_filter,
)

# ── FactorCluster 枚举 ──────────────────────────────────────────────────


class TestFactorCluster:
    def test_enum_values(self) -> None:
        assert FactorCluster.VALUE_QUALITY == "value_quality"
        assert FactorCluster.TREND_MOMENTUM == "trend_momentum"
        assert FactorCluster.STRUCTURE == "structure"
        assert FactorCluster.CAPITAL_FLOW == "capital_flow"

    def test_all_clusters_covered(self) -> None:
        assert set(FactorCluster) == {FactorCluster.VALUE_QUALITY, FactorCluster.TREND_MOMENTUM, FactorCluster.STRUCTURE, FactorCluster.CAPITAL_FLOW}


# ── 权重配置 ─────────────────────────────────────────────────────────────


class TestClusterWeights:
    def test_base_weights_sum_to_one(self) -> None:
        total = sum(BASE_CLUSTER_WEIGHTS.values())
        assert total == pytest.approx(1.0, abs=1e-9)

    def test_base_weights_cover_all_clusters(self) -> None:
        assert set(BASE_CLUSTER_WEIGHTS.keys()) == set(FactorCluster)

    def test_market_state_weights_sum_to_one(self) -> None:
        for state, weights in MARKET_STATE_WEIGHTS.items():
            total = sum(weights.values())
            assert total == pytest.approx(1.0, abs=1e-9), f"{state} 权重和不为 1: {total}"
            assert set(weights.keys()) == set(FactorCluster), f"{state} 缺少簇权重"

    def test_bull_weights_favor_trend(self) -> None:
        bull = MARKET_STATE_WEIGHTS["BULL"]
        assert bull[FactorCluster.TREND_MOMENTUM] == 0.40
        assert bull[FactorCluster.VALUE_QUALITY] == 0.20

    def test_bear_weights_favor_value(self) -> None:
        bear = MARKET_STATE_WEIGHTS["BEAR"]
        assert bear[FactorCluster.VALUE_QUALITY] == 0.50
        assert bear[FactorCluster.TREND_MOMENTUM] == 0.10

    def test_sideways_weights_balanced(self) -> None:
        sw = MARKET_STATE_WEIGHTS["SIDEWAYS"]
        assert sw[FactorCluster.VALUE_QUALITY] == 0.30
        assert sw[FactorCluster.TREND_MOMENTUM] == 0.25


# ── get_cluster_weights ─────────────────────────────────────────────────


class TestGetClusterWeights:
    def test_bull_state(self) -> None:
        w = get_cluster_weights("BULL")
        assert w[FactorCluster.TREND_MOMENTUM] == 0.40

    def test_bear_state(self) -> None:
        w = get_cluster_weights("BEAR")
        assert w[FactorCluster.VALUE_QUALITY] == 0.50

    def test_sideways_state(self) -> None:
        w = get_cluster_weights("SIDEWAYS")
        assert w[FactorCluster.VALUE_QUALITY] == 0.30

    def test_unknown_state_falls_back_to_base(self) -> None:
        w = get_cluster_weights("UNKNOWN")
        assert w == BASE_CLUSTER_WEIGHTS

    def test_lowercase_state(self) -> None:
        w = get_cluster_weights("bull")
        assert w[FactorCluster.TREND_MOMENTUM] == 0.40


# ── CLUSTER_SOURCES / SOURCE_TO_CLUSTER ─────────────────────────────────


class TestClusterSourceMapping:
    def test_cluster_sources_cover_all_clusters(self) -> None:
        assert set(ClusterScore.__dataclass_fields__.keys()) >= {
            "cluster",
            "weight",
            "hit_sources",
            "hit_count",
            "max_possible",
            "raw_score",
            "weighted_score",
        }

    def test_source_to_cluster_reverse(self) -> None:
        for cluster, sources in __import__("trade_krono_cli.factor_clusters", fromlist=["CLUSTER_SOURCES"]).CLUSTER_SOURCES.items():
            for src in sources:
                assert SOURCE_TO_CLUSTER[src] == cluster

    def test_unknown_source_maps_to_none(self) -> None:
        from trade_krono_cli.factor_clusters import SOURCE_TO_CLUSTER

        assert SOURCE_TO_CLUSTER.get("nonexistent_source") is None


# ── ClusterScore 数据类 ─────────────────────────────────────────────────


class TestClusterScore:
    def test_defaults(self) -> None:
        s = ClusterScore(cluster=FactorCluster.VALUE_QUALITY, weight=0.3)
        assert s.hit_sources == []
        assert s.hit_count == 0
        assert s.max_possible == 0
        assert s.raw_score == 0.0
        assert s.weighted_score == 0.0

    def test_full_init(self) -> None:
        s = ClusterScore(
            cluster=FactorCluster.TREND_MOMENTUM,
            weight=0.25,
            hit_sources=["resonance", "double_ma"],
            hit_count=2,
            max_possible=4,
            raw_score=0.5,
            weighted_score=0.125,
        )
        assert s.cluster == FactorCluster.TREND_MOMENTUM
        assert s.weight == 0.25
        assert s.hit_sources == ["resonance", "double_ma"]
        assert s.hit_count == 2
        assert s.max_possible == 4
        assert s.raw_score == 0.5
        assert s.weighted_score == 0.125


# ── ResonanceResult 数据类 ──────────────────────────────────────────────


class TestResonanceResult:
    def test_defaults(self) -> None:
        r = ResonanceResult(
            ticker="sh.600519",
            cluster_scores={},
            total_weighted_score=0.0,
            cross_cluster_bonus=0.0,
            final_score=0.0,
            market_state="SIDEWAYS",
        )
        assert r.hit_sources == []
        assert r.hit_count == 0

    def test_to_dict(self) -> None:
        cs = ClusterScore(
            cluster=FactorCluster.VALUE_QUALITY,
            weight=0.3,
            hit_sources=["whitelist"],
            hit_count=1,
            max_possible=2,
            raw_score=0.5,
            weighted_score=0.15,
        )
        r = ResonanceResult(
            ticker="sh.600519",
            cluster_scores={FactorCluster.VALUE_QUALITY: cs},
            total_weighted_score=0.45,
            cross_cluster_bonus=0.05,
            final_score=0.50,
            market_state="BULL",
            hit_sources=["whitelist"],
            hit_count=1,
        )
        d = r.to_dict()
        assert d["ticker"] == "sh.600519"
        assert d["total_weighted_score"] == 0.45
        assert d["cross_cluster_bonus"] == 0.05
        assert d["final_score"] == 0.5
        assert d["market_state"] == "BULL"
        assert d["hit_sources"] == ["whitelist"]
        assert d["hit_count"] == 1
        assert "cluster_details" in d
        assert d["cluster_details"]["value_quality"]["weight"] == 0.3
        assert d["cluster_details"]["value_quality"]["hit_count"] == 1
        assert d["cluster_details"]["value_quality"]["raw_score"] == 0.5
        assert d["cluster_details"]["value_quality"]["weighted_score"] == 0.15


# ── calculate_cluster_scores ────────────────────────────────────────────


class TestCalculateClusterScores:
    def test_no_hits_all_zero(self) -> None:
        scores, total, bonus = calculate_cluster_scores("sh.600519", [], "SIDEWAYS")
        assert total == 0.0
        assert bonus == 0.0
        for cluster in FactorCluster:
            s = scores[cluster]
            assert s.hit_count == 0
            assert s.raw_score == 0.0
            assert s.weighted_score == 0.0

    def test_single_source_single_cluster(self) -> None:
        scores, total, bonus = calculate_cluster_scores(
            "sh.600519", ["whitelist"], "SIDEWAYS"
        )
        # whitelist → value_quality 簇，max_sources=2，hit=1，raw=0.5，weight=0.3
        vq = scores[FactorCluster.VALUE_QUALITY]
        assert vq.hit_count == 1
        assert vq.raw_score == pytest.approx(0.5)
        assert vq.weighted_score == pytest.approx(0.15)
        # Only one cluster active → no cross bonus
        assert bonus == 0.0
        assert total == pytest.approx(0.15)

    def test_two_clusters_gives_cross_bonus(self) -> None:
        scores, total, bonus = calculate_cluster_scores(
            "sh.600519", ["whitelist", "resonance"], "SIDEWAYS"
        )
        assert bonus == pytest.approx(0.05)  # 2 簇 → +0.05
        assert total > 0.0

    def test_three_clusters_gives_higher_bonus(self) -> None:
        _, _, b2 = calculate_cluster_scores(
            "sh.600519", ["whitelist", "resonance"], "SIDEWAYS"
        )
        _, _, b3 = calculate_cluster_scores(
            "sh.600519", ["whitelist", "resonance", "czsc_bi_ma"], "SIDEWAYS"
        )
        assert b3 == pytest.approx(0.10)  # 3 簇 → +0.10
        assert b3 > b2

    def test_four_clusters_max_bonus(self) -> None:
        _, _, b4 = calculate_cluster_scores(
            "sh.600519",
            ["whitelist", "resonance", "czsc_bi_ma", "intraday"],
            "SIDEWAYS",
        )
        assert b4 == pytest.approx(0.15)  # 4 簇 → +0.15 (上限)

    def test_market_state_affects_weights(self) -> None:
        _, total_bull, _ = calculate_cluster_scores(
            "sh.600519", ["resonance"], "BULL"
        )
        _, total_bear, _ = calculate_cluster_scores(
            "sh.600519", ["resonance"], "BEAR"
        )
        # BULL 给 trend_momentum 簇更高权重 (0.40 vs 0.10)
        assert total_bull > total_bear

    def test_unknown_source_ignored(self) -> None:
        scores, total, bonus = calculate_cluster_scores(
            "sh.600519", ["nonexistent_source"], "SIDEWAYS"
        )
        assert total == 0.0
        assert bonus == 0.0


# ── build_resonance_result ─────────────────────────────────────────────


class TestBuildResonanceResult:
    def test_basic(self) -> None:
        r = build_resonance_result("sh.600519", ["whitelist"], "SIDEWAYS")
        assert r.ticker == "sh.600519"
        assert r.market_state == "SIDEWAYS"
        assert r.hit_sources == ["whitelist"]
        assert r.hit_count == 1
        assert 0.0 <= r.final_score <= 1.0

    def test_final_score_capped_at_one(self) -> None:
        r = build_resonance_result(
            "sh.600519",
            ["whitelist", "resonance", "czsc_bi_ma", "intraday"],
            "SIDEWAYS",
        )
        assert r.final_score <= 1.0

    def test_custom_market_state(self) -> None:
        r = build_resonance_result("sh.600519", ["whitelist"], "BULL")
        assert r.market_state == "BULL"


# ── filter_by_resonance ─────────────────────────────────────────────────


class TestFilterByResonance:
    def test_empty_candidates(self) -> None:
        result = filter_by_resonance([])
        assert result == []

    def test_all_pass(self) -> None:
        candidates = [
            {"code": "sh.600519", "hit_sources": ["whitelist", "resonance"]},
            {"code": "sz.000858", "hit_sources": ["whitelist", "double_ma"]},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=1)
        assert len(result) == 2

    def test_min_final_score_filter(self) -> None:
        candidates = [
            {"code": "sh.600519", "hit_sources": ["whitelist"]},
            {"code": "sz.000858", "hit_sources": ["whitelist", "resonance", "czsc_bi_ma", "intraday"]},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.5, min_active_clusters=1)
        assert len(result) == 1
        assert result[0]["code"] == "sz.000858"

    def test_min_active_clusters_filter(self) -> None:
        candidates = [
            {"code": "sh.600519", "hit_sources": ["whitelist"]},  # 1 cluster
            {"code": "sz.000858", "hit_sources": ["whitelist", "resonance"]},  # 2 clusters
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=2)
        assert len(result) == 1
        assert result[0]["code"] == "sz.000858"

    def test_ticker_field_fallback(self) -> None:
        candidates = [
            {"ticker": "sh.600519", "sources": ["whitelist", "resonance"]},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=1)
        assert len(result) == 1

    def test_missing_ticker_or_sources_skipped(self) -> None:
        candidates = [
            {"code": "", "hit_sources": ["whitelist"]},
            {"code": "sh.600519", "hit_sources": []},
            {},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=1)
        assert len(result) == 0

    def test_sorted_by_final_score_desc(self) -> None:
        candidates = [
            {"code": "sh.600519", "hit_sources": ["whitelist"]},
            {"code": "sz.000858", "hit_sources": ["whitelist", "resonance", "czsc_bi_ma", "intraday"]},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=1)
        assert result[0]["code"] == "sz.000858"
        assert result[0]["final_score"] >= result[-1]["final_score"]

    def test_adds_resonance_result_and_final_score(self) -> None:
        candidates = [
            {"code": "sh.600519", "hit_sources": ["whitelist", "resonance"]},
        ]
        result = filter_by_resonance(candidates, min_final_score=0.0, min_active_clusters=1)
        assert "resonance_result" in result[0]
        assert "final_score" in result[0]
        assert result[0]["resonance_result"]["ticker"] == "sh.600519"


# ── legacy_intersection_filter ─────────────────────────────────────────


class TestLegacyIntersectionFilter:
    def test_empty_input(self) -> None:
        result = legacy_intersection_filter({})
        assert result == []

    def test_basic_intersection(self) -> None:
        source_sets = {
            "whitelist": {"sh.600519", "sz.000858"},
            "six_dim": {"sh.600519", "sh.600036"},
            "resonance": {"sh.600519"},
            "double_ma": {"sh.600519"},
        }
        result = legacy_intersection_filter(source_sets, min_sources=3)
        assert len(result) == 1
        assert result[0]["code"] == "sh.600519"
        assert result[0]["hit_count"] == 4

    def test_min_sources_default_4(self) -> None:
        source_sets = {
            "a": {"sh.600519", "sz.000858"},
            "b": {"sh.600519"},
            "c": {"sh.600519"},
            "d": {"sh.600519"},
        }
        result = legacy_intersection_filter(source_sets)  # min_sources=4 default
        assert len(result) == 1
        assert result[0]["code"] == "sh.600519"

    def test_sorted_by_hit_count_desc(self) -> None:
        source_sets = {
            "a": {"sh.600519", "sz.000858"},
            "b": {"sh.600519"},
            "c": {"sh.600519"},
        }
        result = legacy_intersection_filter(source_sets, min_sources=2)
        assert result[0]["code"] == "sh.600519"  # hit_count=3 > sz.000858 hit_count=1
        assert result[0]["hit_count"] >= result[-1]["hit_count"]
