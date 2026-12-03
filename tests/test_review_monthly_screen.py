"""scripts/review_monthly_screen.py 单元测试。

覆盖：
  - _iter_past_dates 日期生成
  - _collect_review 汇总文件统计（缺失/损坏文件跳过、计数、首次/最近日期、来源聚合）
  - _build_top10 排序（次数降序、代码升序）
  - _build_recent_top 新上榜定义（倒数5日首次出现）与排序稳定性
  - _compute_ticker_change_pct 涨幅计算（mock K 线）
  - main 推送路径（mock push_feishu，禁止真实飞书推送）
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any  # 测试辅助函数 payload 类型为动态 dict
from unittest.mock import patch

import pandas as pd

if TYPE_CHECKING:
    from pathlib import Path

from scripts import review_monthly_screen as rms

# ═══════════════════════════════════════════════════════════════════════════════
# _iter_past_dates
# ═══════════════════════════════════════════════════════════════════════════════


class TestIterPastDates:
    def test_generates_days_inclusive(self) -> None:
        """含 start_date 往前推 days 天，共 days 个日期。"""
        dates = rms._iter_past_dates("2026-12-10", 3)
        assert dates == ["2026-12-10", "2026-12-09", "2026-12-08"]

    def test_single_day(self) -> None:
        assert rms._iter_past_dates("2026-12-10", 1) == ["2026-12-10"]


# ═══════════════════════════════════════════════════════════════════════════════
# _collect_review
# ═══════════════════════════════════════════════════════════════════════════════


def _write_summary(
    results_dir: Path,
    date_str: str,
    analyzed: list[dict[str, Any]],
) -> None:
    dc = date_str.replace("-", "")
    (results_dir / f"combined_intersection_{dc}.json").write_text(
        json.dumps({"date": date_str, "analyzed": analyzed}),
        encoding="utf-8",
    )


class TestCollectReview:
    def test_counts_and_dates(self, tmp_path: Path) -> None:
        """多日上榜：计数累加，首次/最近日期正确维护。"""
        _write_summary(tmp_path, "2026-12-08", [{"code": "600519", "name": "贵州茅台", "sources": ["buffett"]}])
        _write_summary(
            tmp_path,
            "2026-12-09",
            [
                {"code": "600519", "sources": ["double_ma"]},
                {"code": "000858", "name": "五粮液", "sources": ["macd_ma"]},
            ],
        )

        review, days_with_data = rms._collect_review(
            tmp_path, ["2026-12-09", "2026-12-08", "2026-12-07"]
        )
        assert days_with_data == 2
        assert review["600519"]["count"] == 2
        assert review["600519"]["first_date"] == "2026-12-08"
        assert review["600519"]["last_date"] == "2026-12-09"
        assert review["600519"]["sources"] == ["buffett", "double_ma"]
        assert review["000858"]["count"] == 1

    def test_missing_and_corrupt_files_skipped(self, tmp_path: Path) -> None:
        """缺失与损坏文件跳过，不计入交易日数，不阻断统计。"""
        _write_summary(tmp_path, "2026-12-09", [{"code": "600519"}])
        (tmp_path / "combined_intersection_20261208.json").write_text(
            "{not valid json", encoding="utf-8"
        )

        review, days_with_data = rms._collect_review(
            tmp_path, ["2026-12-09", "2026-12-08"]
        )
        assert days_with_data == 1
        assert list(review) == ["600519"]

    def test_analyzed_not_list_skipped(self, tmp_path: Path) -> None:
        """analyzed 非列表的文件不计入交易日数。"""
        dc = "20261209"
        (tmp_path / f"combined_intersection_{dc}.json").write_text(
            json.dumps({"analyzed": "not-a-list"}), encoding="utf-8"
        )
        review, days_with_data = rms._collect_review(tmp_path, ["2026-12-09"])
        assert review == {}
        assert days_with_data == 0

    def test_entry_without_code_skipped(self, tmp_path: Path) -> None:
        """无 code 的条目不计入。"""
        _write_summary(tmp_path, "2026-12-09", [{"name": "无代码"}])
        review, _ = rms._collect_review(tmp_path, ["2026-12-09"])
        assert review == {}


# ═══════════════════════════════════════════════════════════════════════════════
# _build_top10
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildTop10:
    def _review(self) -> dict[str, dict[str, Any]]:
        return {
            "000858": {"code": "000858", "count": 5, "first_date": "2026-12-01", "last_date": "2026-12-09", "sources": []},
            "600519": {"code": "600519", "count": 8, "first_date": "2026-12-01", "last_date": "2026-12-09", "sources": []},
            "300750": {"code": "300750", "count": 8, "first_date": "2026-12-01", "last_date": "2026-12-09", "sources": []},
        }

    def test_count_desc_code_asc(self) -> None:
        """次数降序；同次数按代码升序。"""
        top = rms._build_top10(self._review(), 10)
        assert [e["code"] for e in top] == ["300750", "600519", "000858"]

    def test_top_n_truncation(self) -> None:
        top = rms._build_top10(self._review(), 2)
        assert len(top) == 2
        assert top[0]["code"] == "300750"


# ═══════════════════════════════════════════════════════════════════════════════
# _build_recent_top
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildRecentTop:
    def test_only_first_appearance_in_last_5_days(self) -> None:
        """新上榜 = first_date 落在 dates[:5]（倒数5个自然日）。"""
        review = {
            # 首次出现在倒数5日内 → 新上榜
            "000001": {"code": "000001", "first_date": "2026-12-07", "last_date": "2026-12-09", "sources": []},
            # 首次出现在前25日 → 非新上榜
            "000002": {"code": "000002", "first_date": "2026-12-01", "last_date": "2026-12-09", "sources": []},
        }
        dates = [f"2026-12-{d:02d}" for d in range(9, 0, -1)]  # 12-09 ~ 12-01
        recent = rms._build_recent_top(review, dates, top_n=5)
        assert [e["code"] for e in recent] == ["000001"]

    def test_empty_when_no_new_entries(self) -> None:
        review = {
            "000002": {"code": "000002", "first_date": "2026-12-01", "last_date": "2026-12-09", "sources": []},
        }
        dates = [f"2026-12-{d:02d}" for d in range(9, 0, -1)]
        assert rms._build_recent_top(review, dates, top_n=5) == []

    def test_tie_broken_by_code_ascending(self) -> None:
        """同 last_date 时按代码升序（稳定排序）。"""
        review = {
            "000099": {"code": "000099", "first_date": "2026-12-08", "last_date": "2026-12-09", "sources": []},
            "000001": {"code": "000001", "first_date": "2026-12-08", "last_date": "2026-12-09", "sources": []},
            "000002": {"code": "000002", "first_date": "2026-12-08", "last_date": "2026-12-09", "sources": []},
        }
        dates = [f"2026-12-{d:02d}" for d in range(9, 0, -1)]
        recent = rms._build_recent_top(review, dates, top_n=5)
        assert [e["code"] for e in recent] == ["000001", "000002", "000099"]

    def test_shorter_than_top_n_dates(self) -> None:
        """dates 不足 top_n 时用全部日期作为新上榜窗口。"""
        review = {
            "000001": {"code": "000001", "first_date": "2026-12-02", "last_date": "2026-12-03", "sources": []},
        }
        recent = rms._build_recent_top(review, ["2026-12-03", "2026-12-02"], top_n=5)
        assert [e["code"] for e in recent] == ["000001"]


# ═══════════════════════════════════════════════════════════════════════════════
# _compute_ticker_change_pct
# ═══════════════════════════════════════════════════════════════════════════════


class TestComputeChangePct:
    def _kline_df(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "timestamps": pd.to_datetime(["2026-11-01", "2026-12-09"]),
                "close": [10.0, 12.0],
            }
        )

    def test_change_calculation(self) -> None:
        """(12 - 10) / 10 * 100 = 20%。"""
        with patch.object(rms, "get_kline", return_value=self._kline_df()):
            change_pct, source = rms._compute_ticker_change_pct("600519", "2026-12-09", days=30)
            assert change_pct == 20.0
            assert source == "未复权"

    def test_no_data_returns_none(self) -> None:
        with patch.object(rms, "get_kline", return_value=None):
            change_pct, source = rms._compute_ticker_change_pct("600519", "2026-12-09")
            assert change_pct is None
            assert source == "无数据"

    def test_single_row_returns_none(self) -> None:
        df = pd.DataFrame({"timestamps": pd.to_datetime(["2026-12-09"]), "close": [12.0]})
        with patch.object(rms, "get_kline", return_value=df):
            change_pct, source = rms._compute_ticker_change_pct("600519", "2026-12-09")
            assert change_pct is None
            assert source == "未复权"


# ═══════════════════════════════════════════════════════════════════════════════
# main 推送路径（mock push_feishu，禁止真实推送）
# ═══════════════════════════════════════════════════════════════════════════════


class TestMainPush:
    def test_main_pushes_when_flag_set(self, tmp_path: Path) -> None:
        """--push 1 时调用 push_feishu（mock），不触发真实推送。"""
        _write_summary(tmp_path, "2026-12-09", [{"code": "600519", "name": "贵州茅台", "sources": ["buffett"]}])

        with (
            patch.object(rms, "get_settings") as mock_settings,
            patch.object(rms, "push_feishu", return_value=True) as mock_push,
            patch.object(rms, "expected_trading_day", return_value="2026-12-09"),
            patch.object(rms, "get_kline", return_value=None),
        ):
            mock_settings.return_value.results_dir = str(tmp_path)
            old_argv = sys.argv
            try:
                sys.argv = ["review_monthly_screen.py", "--date", "2026-12-09", "--push", "1"]
                rms.main()
            finally:
                sys.argv = old_argv

        mock_push.assert_called_once()
        content = mock_push.call_args.kwargs["content"]
        assert "600519" in content
        assert "贵州茅台" in content

    def test_main_skips_push_when_flag_zero(self, tmp_path: Path) -> None:
        """--push 0 时不调用 push_feishu。"""
        _write_summary(tmp_path, "2026-12-09", [{"code": "600519"}])

        with (
            patch.object(rms, "get_settings") as mock_settings,
            patch.object(rms, "push_feishu", return_value=True) as mock_push,
            patch.object(rms, "expected_trading_day", return_value="2026-12-09"),
        ):
            mock_settings.return_value.results_dir = str(tmp_path)
            old_argv = sys.argv
            try:
                sys.argv = ["review_monthly_screen.py", "--date", "2026-12-09", "--push", "0"]
                rms.main()
            finally:
                sys.argv = old_argv

        mock_push.assert_not_called()
