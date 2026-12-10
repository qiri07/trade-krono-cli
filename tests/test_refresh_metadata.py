"""tests for scripts.fetch_reference_data — TTL 刷新机制 + 部分合并模式."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from scripts.fetch_reference_data import (
    _load_existing_metadata,
    main,
    metadata_age_hours,
    refresh_metadata_if_stale,
)

# Submodule paths for monkeypatch targets
_FRD_METADATA_FILE = "scripts.fetch_reference_data.persistence.METADATA_FILE"
_FRD_TIME_TIME = "scripts.fetch_reference_data.persistence.time.time"
_FRD_METADATA_AGE_HOURS = "scripts.fetch_reference_data.persistence.metadata_age_hours"
_FRD_MAIN = "scripts.fetch_reference_data.cli.main"
_FRD_LOAD_CHECKPOINT = "scripts.fetch_reference_data.persistence.load_checkpoint"
_FRD_LOAD_EXISTING = "scripts.fetch_reference_data.persistence._load_existing_metadata"
_FRD_GET_ALL_TICKERS = "scripts.fetch_reference_data.cli.get_all_tickers"
_FRD_FETCH_AKSHARE = "scripts.fetch_reference_data.akshare_source._fetch_akshare_all_metadata"

if TYPE_CHECKING:
    from pathlib import Path


class TestMetadataAgeHours:
    """metadata.json 时效判断."""

    def test_returns_none_when_missing(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(_FRD_METADATA_FILE, tmp_path / "nope.json")
        assert metadata_age_hours() is None

    def test_fresh_file_under_24h(self, tmp_path: Path, monkeypatch) -> None:
        f = tmp_path / "metadata.json"
        f.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(_FRD_METADATA_FILE, f)
        monkeypatch.setattr(
            _FRD_TIME_TIME, lambda: f.stat().st_mtime + 3600
        )
        age = metadata_age_hours()
        assert age is not None and age == 1.0


class TestLoadExistingMetadata:
    """读取/损坏 metadata.json 的降级行为."""

    def test_returns_empty_when_missing(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(_FRD_METADATA_FILE, tmp_path / "nope.json")
        assert _load_existing_metadata() == {}

    def test_corrupt_json_returns_empty(self, tmp_path: Path, monkeypatch) -> None:
        f = tmp_path / "metadata.json"
        f.write_text("{not valid json", encoding="utf-8")
        monkeypatch.setattr(_FRD_METADATA_FILE, f)
        assert _load_existing_metadata() == {}

    def test_valid_json_passthrough(self, tmp_path: Path, monkeypatch) -> None:
        f = tmp_path / "metadata.json"
        data = {"sh.600519": {"pe_ttm": 8.1}, "sz.000858": None}
        f.write_text(json.dumps(data), encoding="utf-8")
        monkeypatch.setattr(_FRD_METADATA_FILE, f)
        assert _load_existing_metadata() == data


class TestRefreshIfStale:
    """TTL 判断逻辑（不触发真实网络拉取）."""

    def test_fresh_metadata_skips_refresh(self, monkeypatch) -> None:
        monkeypatch.setattr(_FRD_METADATA_AGE_HOURS, lambda: 2.0)
        main_mock = MagicMock()
        monkeypatch.setattr(_FRD_MAIN, main_mock)
        assert refresh_metadata_if_stale(max_age_hours=24.0) is False
        main_mock.assert_not_called()

    def test_stale_metadata_triggers_full_refresh(self, monkeypatch) -> None:
        monkeypatch.setattr(_FRD_METADATA_AGE_HOURS, lambda: 30.0)
        monkeypatch.setattr(_FRD_LOAD_CHECKPOINT, lambda: {})
        main_mock = MagicMock()
        monkeypatch.setattr(_FRD_MAIN, main_mock)
        assert refresh_metadata_if_stale(max_age_hours=24.0) is True
        main_mock.assert_called_once_with(tickers_input=None, resume=False)

    def test_missing_metadata_triggers_full_refresh(self, monkeypatch) -> None:
        monkeypatch.setattr(_FRD_METADATA_AGE_HOURS, lambda: None)
        monkeypatch.setattr(_FRD_LOAD_CHECKPOINT, lambda: {})
        main_mock = MagicMock()
        monkeypatch.setattr(_FRD_MAIN, main_mock)
        assert refresh_metadata_if_stale() is True
        main_mock.assert_called_once_with(tickers_input=None, resume=False)


class TestMainPartialMerge:
    """--tickers 部分拉取合并模式：不覆盖现有全量数据."""

    def test_partial_mode_preserves_existing_entries(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        existing = {"sh.600519": {"pe_ttm": 8.1}}
        metadata_file = tmp_path / "metadata.json"
        monkeypatch.setattr(_FRD_LOAD_EXISTING, lambda: existing)
        monkeypatch.setattr(_FRD_GET_ALL_TICKERS, lambda: ["sh.600519"])
        monkeypatch.setattr(_FRD_METADATA_FILE, metadata_file)
        # 新实现使用 akshare 批量获取：mock _fetch_akshare_all_metadata 返回固定数据
        monkeypatch.setattr(
            _FRD_FETCH_AKSHARE,
            lambda: {"sh.600519": {"ticker": "sh.600519", "pe_ttm": 9.0, "name": "测试股票"}},
        )
        main(["sh.600519"])
        written = json.loads(metadata_file.read_text(encoding="utf-8"))
        assert written["sh.600519"]["pe_ttm"] == 9.0
        assert written["sh.600519"]["name"] == "测试股票"

    def test_full_mode_rebuilds_from_scratch(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        metadata_file = tmp_path / "metadata.json"
        monkeypatch.setattr(_FRD_GET_ALL_TICKERS, lambda: ["sh.600519", "sz.000858"])
        # 全量模式重建：mock akshare 批量获取返回两只股票
        monkeypatch.setattr(
            _FRD_FETCH_AKSHARE,
            lambda: {
                "sh.600519": {"ticker": "sh.600519", "pe_ttm": 1.0},
                "sz.000858": {"ticker": "sz.000858", "pe_ttm": 2.0},
            },
        )
        # 全量模式重建：现有 metadata 视为空，只保留本次拉取结果
        monkeypatch.setattr(_FRD_LOAD_EXISTING, lambda: {})
        monkeypatch.setattr(_FRD_LOAD_CHECKPOINT, lambda: {})
        monkeypatch.setattr(_FRD_METADATA_FILE, metadata_file)
        main(None)
        written = json.loads(metadata_file.read_text(encoding="utf-8"))
        assert set(written.keys()) == {"sh.600519", "sz.000858"}
