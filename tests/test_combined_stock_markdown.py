#!/usr/bin/env python3
"""combined_stock_markdown 测试 — Markdown 报告渲染。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from scripts.combined_stock_markdown import (
    _active_clusters,
    _cluster_scores,
    _fmt,
    _score_bar,
    build_markdown_report,
    render_cluster_radar,
    render_market_state,
    write_markdown_report,
)


def _payload(analyzed: list[dict] | None = None) -> dict:
    """构造一个最小可用的汇总负载。"""
    return {
        "date": "2026-11-27",
        "market_state": {
            "state": "SIDEWAYS",
            "confidence": 0.53,
            "score": -0.23,
            "index_symbol": "sh.000001",
            "details": {
                "ma_trend": -1.0,
                "ma_slope": -1.0,
                "breadth": 1.0,
                "volume_trend": 0.5,
                "volatility": -0.5,
                "momentum": -0.38,
            },
        },
        "min_score": 0.2,
        "min_clusters": 2,
        "min_sources": 4,
        "cluster_weights": {
            "value_quality": 0.3,
            "trend_momentum": 0.25,
            "structure": 0.25,
            "capital_flow": 0.2,
        },
        "candidates_total": len(analyzed or []),
        "analyzed": analyzed or [],
    }


def _entry(
    code: str = "601318",
    name: str = "中国平安",
    final_score: float = 0.7083,
    risk_level: str = "low",
    alerts: list | None = None,
    backtest: dict | None = None,
) -> dict:
    """构造单只候选条目。"""
    return {
        "code": code,
        "name": name,
        "hit_count": 5,
        "sources": ["double_ma", "macd_ma"],
        "score": 60.0,
        "close": 55.01,
        "risk_level": risk_level,
        "risk_alerts": alerts or [],
        "backtest": backtest,
        "resonance": {
            "ticker": code,
            "total_weighted_score": 0.5583,
            "cross_cluster_bonus": 0.15,
            "final_score": final_score,
            "market_state": "SIDEWAYS",
            "hit_sources": ["double_ma"],
            "hit_count": 5,
            "cluster_details": {
                "value_quality": {"raw_score": 0.5, "hit_count": 1},
                "trend_momentum": {"raw_score": 0.5, "hit_count": 2},
                "structure": {"raw_score": 0.3333, "hit_count": 1},
                "capital_flow": {"raw_score": 1.0, "hit_count": 1},
            },
        },
    }


class TestHelpers:
    """辅助函数测试。"""

    def test_fmt_none(self) -> None:
        assert _fmt(None) == "—"

    def test_fmt_number(self) -> None:
        assert _fmt(1.234, 2, "%") == "1.23%"

    def test_fmt_bool(self) -> None:
        assert _fmt(True) == "是"

    def test_score_bar_bounds(self) -> None:
        assert _score_bar(0.0, 5) == "░░░░░"
        assert _score_bar(1.0, 5) == "█████"
        assert _score_bar(1.5, 5) == "█████"
        assert _score_bar(-1.0, 5) == "░░░░░"

    def test_cluster_scores(self) -> None:
        scores = _cluster_scores(_entry())
        assert scores["value_quality"] == pytest.approx(0.5)
        assert scores["capital_flow"] == pytest.approx(1.0)

    def test_cluster_scores_missing(self) -> None:
        scores = _cluster_scores({"code": "600519"})
        assert set(scores) == {"value_quality", "trend_momentum", "structure", "capital_flow"}
        assert all(v == 0.0 for v in scores.values())

    def test_active_clusters(self) -> None:
        active = _active_clusters(_entry())
        assert active == ["价值/质量", "趋势动量", "结构形态", "资金筹码"]


class TestRadar:
    """雷达图渲染测试。"""

    def test_size_and_marks(self) -> None:
        rows = render_cluster_radar(
            {
                "value_quality": 1.0,
                "trend_momentum": 0.5,
                "structure": 0.25,
                "capital_flow": 0.75,
            }
        )
        assert len(rows) == 13
        joined = "\n".join(rows)
        assert joined.count("●") == 4
        assert "+" in joined

    def test_all_zero(self) -> None:
        rows = render_cluster_radar(
            {"value_quality": 0.0, "trend_momentum": 0.0, "structure": 0.0, "capital_flow": 0.0}
        )
        assert len(rows) == 13
        assert "\n".join(rows).count("●") == 4

    def test_no_trailing_spaces(self) -> None:
        rows = render_cluster_radar({"value_quality": 0.3})
        assert all(not row.endswith(" ") for row in rows)


class TestSections:
    """章节渲染测试。"""

    def test_market_state_section(self) -> None:
        lines = render_market_state(_payload())
        text = "\n".join(lines)
        assert "## 一、市场状态解读" in text
        assert "SIDEWAYS" in text
        assert "震荡市" in text
        assert "均线趋势" in text
        assert "当前因子簇权重" in text

    def test_market_state_unknown(self) -> None:
        payload = _payload()
        payload["market_state"] = {"state": "UNKNOWN"}
        text = "\n".join(render_market_state(payload))
        assert "UNKNOWN" in text


class TestBuildReport:
    """完整报告测试。"""

    def test_full_report_structure(self) -> None:
        md = build_markdown_report(_payload([_entry()]))
        assert "# 多因子共振综合选股报告 · 2026-11-27" in md
        assert "## 一、市场状态解读" in md
        assert "## 二、因子簇雷达图" in md
        assert "## 三、候选明细" in md
        assert "## 四、风控提示" in md
        assert "## 五、回测汇总" in md
        assert "601318" in md

    def test_empty_candidates(self) -> None:
        md = build_markdown_report(_payload([]))
        assert "候选数量：**0**" in md
        assert "_当日无候选，跳过雷达图。_" in md
        assert "_当日无候选。_" in md

    def test_risk_alerts_rendered(self) -> None:
        entry = _entry(
            risk_level="high",
            alerts=[{"level": "high", "message": "波动率异常", "suggestion": "降低仓位"}],
        )
        md = build_markdown_report(_payload([entry]))
        assert "高风险标的" in md
        assert "波动率异常" in md
        assert "降低仓位" in md

    def test_backtest_summary(self) -> None:
        entry = _entry(
            backtest={
                "available": True,
                "total_return_pct": 2.26,
                "win_rate_pct": 50.0,
                "max_drawdown_pct": -0.55,
                "n_trades": 3,
                "n_signals": 5,
            }
        )
        md = build_markdown_report(_payload([entry]))
        assert "有效回测标的 | 1 / 1" in md
        assert "回测收益前 5" in md

    def test_backtest_unavailable(self) -> None:
        md = build_markdown_report(_payload([_entry(backtest=None)]))
        assert "回测无有效成交记录" in md


class TestWriteReport:
    """文件写出测试。"""

    def test_write_creates_file(self, tmp_path: Path) -> None:
        out = write_markdown_report(_payload([_entry()]), tmp_path)
        assert out.name == "combined_intersection_20261127.md"
        assert out.exists()
        assert "多因子共振" in out.read_text(encoding="utf-8")

    def test_write_from_json_payload(self, tmp_path: Path) -> None:
        payload = _payload([_entry()])
        json_path = tmp_path / "combined_intersection_20261127.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        out = write_markdown_report(loaded, tmp_path)
        assert out.exists()
