"""tests for scripts.combined_stock_collect（选股线代码收集与归一化）。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from scripts import combined_stock_collect as csc
from scripts.combined_stock_collect import (
    _codes_from_double_ma,
    _codes_from_json_array,
    _codes_from_launch_signal,
    _codes_from_macd_ma,
    _codes_from_multi_head,
    _codes_from_resonance,
    _codes_from_six_dim,
    _valid_code6,
    collect_source_sets,
)


class TestValidCode6:
    """_valid_code6：6 位数字且非北交所。"""

    @pytest.mark.parametrize("code", ["600519", "000858", "300001", "688001"])
    def test_accepts_a_share(self, code: str) -> None:
        assert _valid_code6(code) is True

    @pytest.mark.parametrize("code", ["920001", "430001", "830001", "870001"])
    def test_rejects_bse(self, code: str) -> None:
        assert _valid_code6(code) is False

    @pytest.mark.parametrize("code", ["60051", "6005190", "abc123", "", "60051A"])
    def test_rejects_invalid(self, code: str) -> None:
        assert _valid_code6(code) is False


class TestCodesFromJsonArray:
    """_codes_from_json_array：JSON 文件代码提取。"""

    def test_top_level_list(self, tmp_path: Path) -> None:
        path = tmp_path / "resonance.json"
        path.write_text(
            json.dumps(
                [
                    {"ticker": "sh.600519"},
                    {"ticker": "sz.000858"},
                    {"ticker": "bj.920001"},
                    {"ticker": "invalid"},
                ]
            ),
            encoding="utf-8",
        )
        assert _codes_from_json_array(path) == {"600519", "000858"}

    def test_items_key(self, tmp_path: Path) -> None:
        path = tmp_path / "six_dim.json"
        path.write_text(
            json.dumps({"results": [{"code": "600519"}, {"code": "000858"}]}),
            encoding="utf-8",
        )
        assert _codes_from_json_array(path, field="code", items_key="results") == {
            "600519",
            "000858",
        }

    def test_predicate(self, tmp_path: Path) -> None:
        path = tmp_path / "launch.json"
        path.write_text(
            json.dumps(
                {
                    "signals": [
                        {"code": "600519", "signal": True},
                        {"code": "000858", "signal": False},
                        {"code": "300001", "signal": True},
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _codes_from_json_array(
            path,
            field="code",
            items_key="signals",
            predicate=lambda item: item.get("signal") is True,
        ) == {"600519", "300001"}

    @pytest.mark.parametrize("bad", ["{not json", ""])
    def test_malformed_or_empty_returns_empty(self, tmp_path: Path, bad: str) -> None:
        path = tmp_path / "bad.json"
        path.write_text(bad, encoding="utf-8")
        assert _codes_from_json_array(path) == set()

    def test_missing_file_returns_empty(self, tmp_path: Path) -> None:
        assert _codes_from_json_array(tmp_path / "none.json") == set()

    def test_dict_without_items_key_returns_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "obj.json"
        path.write_text(json.dumps({"ticker": "600519"}), encoding="utf-8")
        assert _codes_from_json_array(path) == set()


class TestIndividualParsers:
    """各选股线解析器均应复用 _valid_code6 / _codes_from_json_array。"""

    def test_resonance(self, tmp_path: Path) -> None:
        path = tmp_path / "macd_resonance_20261111.json"
        path.write_text(
            json.dumps([{"ticker": "sh.600519"}, {"ticker": "bj.920001"}]),
            encoding="utf-8",
        )
        assert _codes_from_resonance(path) == {"600519"}

    def test_double_ma_and_macd_ma_share_format(self, tmp_path: Path) -> None:
        path = tmp_path / "double_ma_golden_cross_20261111.json"
        path.write_text(
            json.dumps([{"ticker": "sz.000858"}]), encoding="utf-8"
        )
        assert _codes_from_double_ma(path) == {"000858"}
        assert _codes_from_macd_ma(path) == {"000858"}

    def test_multi_head_txt(self, tmp_path: Path) -> None:
        path = tmp_path / "multi_head_20261111.txt"
        path.write_text(
            "sh.600519 up\nsz.000858 up\nbj.920001 ignore\n", encoding="utf-8"
        )
        assert _codes_from_multi_head(path) == {"600519", "000858"}

    def test_six_dim(self, tmp_path: Path) -> None:
        path = tmp_path / "six_dim_screen_20261111.json"
        path.write_text(
            json.dumps({"results": [{"code": "600519"}, {"code": "bj.920001"}]}),
            encoding="utf-8",
        )
        assert _codes_from_six_dim(path) == {"600519"}

    def test_launch_signal(self, tmp_path: Path) -> None:
        path = tmp_path / "launch_signal_20261111.json"
        path.write_text(
            json.dumps(
                {
                    "signals": [
                        {"code": "600519", "signal": True},
                        {"code": "000858", "signal": False},
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert _codes_from_launch_signal(path) == {"600519"}


class TestCollectSourceSets:
    """collect_source_sets：各选股线汇总与白名单三路并集。"""

    def _write(self, tmp_path: Path) -> None:
        (tmp_path / "buffett_dynamic_whitelist.txt").write_text(
            "600519, 000858", encoding="utf-8"
        )
        (tmp_path / "buffett_screen_20261111.txt").write_text(
            "代码 名称\n---- ----\n600519 贵州茅台\n", encoding="utf-8"
        )
        (tmp_path / "macd_resonance_2026-11-11.json").write_text(
            json.dumps([{"ticker": "sh.600519"}]), encoding="utf-8"
        )
        (tmp_path / "multi_head_20261111.txt").write_text(
            "sh.600519\n", encoding="utf-8"
        )
        (tmp_path / "double_ma_golden_cross_2026-11-11.json").write_text(
            json.dumps([{"ticker": "sz.000858"}]), encoding="utf-8"
        )
        (tmp_path / "macd_ma_screener_20261111.json").write_text(
            json.dumps([{"ticker": "sh.600519"}]), encoding="utf-8"
        )
        (tmp_path / "six_dim_screen_20261111.json").write_text(
            json.dumps({"results": [{"code": "300001"}]}), encoding="utf-8"
        )
        (tmp_path / "launch_signal_20261111.json").write_text(
            json.dumps({"signals": [{"code": "600519", "signal": True}]}),
            encoding="utf-8",
        )
        (tmp_path / "fivemust_screen_20261111.csv").write_text(
            "code,name,close,passed\n600519,贵州茅台,10.0,true\n",
            encoding="utf-8-sig",
        )
        (tmp_path / "matched_bi_ma_20261111.csv").write_text(
            "symbol,dt,close,signals,matched_signals\nsh.600519,2026-11-01,10.0,{},\"[]\"\n",
            encoding="utf-8-sig",
        )
        (tmp_path / "matched_third_buy_20261111.csv").write_text(
            "symbol,dt,close,signals,matched_signals\n", encoding="utf-8-sig"
        )
        (tmp_path / "intraday_scan_20261111_1000.json").write_text(
            json.dumps({"results": [{"ticker": "sz.000858"}]}), encoding="utf-8"
        )

    def test_collects_all_sources(self, tmp_path: Path) -> None:
        self._write(tmp_path)
        source_sets = collect_source_sets(
            "2026-11-11", results_dir=tmp_path, czsc_dir=tmp_path
        )
        assert "600519" in source_sets["whitelist"]
        assert "000858" in source_sets["whitelist"]
        assert source_sets["resonance"] == {"600519"}
        assert source_sets["double_ma"] == {"000858"}
        assert source_sets["macd_ma"] == {"600519"}
        assert source_sets["six_dim"] == {"300001"}
        assert source_sets["launch_signal"] == {"600519"}
        assert source_sets["fivemust"] == {"600519"}
        assert source_sets["czsc_bi_ma"] == {"600519"}
        assert source_sets["intraday"] == {"000858"}

    def test_missing_files_record_zero(self, tmp_path: Path) -> None:
        source_sets = collect_source_sets("2026-11-11", results_dir=tmp_path, czsc_dir=tmp_path)
        assert all(codes == set() for codes in source_sets.values())


class TestNormalizeCode:
    """_normalize_code：统一带前缀 ticker，剔除北交所 / 非法代码。"""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("600519", "sh.600519"),
            ("000858", "sz.000858"),
            ("sz.002911", "sz.002911"),
            ("sh.588000", "sh.588000"),
            ("507", None),
            ("", None),
        ],
    )
    def test_normalize(self, raw: str, expected: str | None) -> None:
        """裸代码补前缀；已带前缀保持；非法长度返回 None。"""
        assert csc._normalize_code(raw) == expected

    def test_bse_returns_none(self) -> None:
        """北交所代码（920 开头）应剔除。"""
        assert csc._normalize_code("920001") is None
        assert csc._normalize_code("bj.920001") is None


class TestNormalizeSourceSets:
    """normalize_source_sets：合并裸代码 / 带前缀两种写法。"""

    def test_merges_prefix_and_bare_variants(self) -> None:
        """sh.600519 与 600519 应合并为同一只股票。"""
        source_sets = {
            "whitelist": {"600519"},
            "intraday": {"sh.600519"},
        }
        normalized = csc.normalize_source_sets(source_sets)
        assert normalized == {"whitelist": {"sh.600519"}, "intraday": {"sh.600519"}}

    def test_drops_bse(self) -> None:
        """北交所代码在归一化阶段剔除。"""
        normalized = csc.normalize_source_sets({"whitelist": {"920001", "600519"}})
        assert normalized == {"whitelist": {"sh.600519"}}
