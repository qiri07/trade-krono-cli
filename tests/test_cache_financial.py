"""测试 FinancialCache — get_financial / set_financial / TTL 过期 / 损坏数据。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from trade_krono_cli.cache.base import Cache
from trade_krono_cli.cache.financial import FinancialCache


@pytest.fixture
def financial_cache(tmp_path: Path) -> FinancialCache:
    c = Cache(db_path=tmp_path / "financial_cache.db")
    return FinancialCache(c)


def test_set_and_get_financial_roundtrip(financial_cache: FinancialCache) -> None:
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 15.0, "pb": 2.0})
    assert financial_cache.get_financial("sh.600519", "2026-09-01") == {"pe_ttm": 15.0, "pb": 2.0}


def test_get_financial_missing_returns_none(financial_cache: FinancialCache) -> None:
    assert financial_cache.get_financial("sh.600519", "2026-09-01") is None


def test_get_financial_expired_returns_none(
    financial_cache: FinancialCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 15.0}, ttl=10)
    original_time = time.time
    monkeypatch.setattr(time, "time", lambda: original_time() + 100)
    assert financial_cache.get_financial("sh.600519", "2026-09-01") is None


def test_get_financial_ttl_negative_expires_immediately(financial_cache: FinancialCache) -> None:
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 15.0}, ttl=-1)
    assert financial_cache.get_financial("sh.600519", "2026-09-01") is None


def test_get_financial_ttl_zero_not_expired(financial_cache: FinancialCache) -> None:
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 15.0}, ttl=0)
    assert financial_cache.get_financial("sh.600519", "2026-09-01") == {"pe_ttm": 15.0}


def test_get_financial_corrupt_json_returns_none(financial_cache: FinancialCache) -> None:
    conn = financial_cache._cache._conn
    conn.execute(
        "INSERT INTO financial_cache (ticker, date, ttl, data, created) VALUES (?, ?, ?, ?, ?)",
        ("sh.600519", "2026-09-01", 90 * 86400, b"not valid json", time.time()),
    )
    conn.commit()
    assert financial_cache.get_financial("sh.600519", "2026-09-01") is None


def test_set_financial_upsert_updates_existing(financial_cache: FinancialCache) -> None:
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 15.0})
    financial_cache.set_financial("sh.600519", "2026-09-01", {"pe_ttm": 20.0})
    assert financial_cache.get_financial("sh.600519", "2026-09-01") == {"pe_ttm": 20.0}
