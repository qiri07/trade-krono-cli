"""tests for scripts.universe_filter：统一前置股票池过滤。

覆盖：
- UniverseRules 默认阈值（市值下限 20 亿）。
- compute_kline_metrics：K 线指标计算（bars / last_date / close / 停牌 / 成交额 / 日期截断）。
- evaluate_ticker：各硬门槛判定（ST / 次新 / 停牌 / 行情滞后 / 低价 / 市值 / 流动性 / 无数据）。
- apply_universe_filter：快照缺失时回退原样返回；存在时按 6 位裸代码求交集，保留 hk.（keep_hk=True）。
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pandas as pd
import pytest

import scripts.universe.financial as uf_financial
import scripts.universe.snapshot as uf_snapshot
import scripts.universe_filter as uf
from scripts.universe_filter import (
    DEFAULT_MIN_MARKET_CAP_YI,
    TickerMetrics,
    UniverseRules,
    apply_universe_filter,
    compute_kline_metrics,
    consume_universe,
    evaluate_ticker,
    load_universe_tickers,
    resolve_universe_file,
)

# ── TickerMetrics / UniverseRules ───────────────────────────────────────


def test_ticker_metrics_passed_empty_reasons() -> None:
    assert TickerMetrics(ticker="sh.600519", reasons=[]).passed is True


def test_ticker_metrics_passed_with_reasons() -> None:
    assert TickerMetrics(ticker="sh.600519", reasons=["st"]).passed is False


def test_universe_rules_default_market_cap_is_20() -> None:
    assert UniverseRules().min_market_cap_yi == DEFAULT_MIN_MARKET_CAP_YI == 20.0


# ── compute_kline_metrics ───────────────────────────────────────────────


def _kline_df(rows: list[dict[str, object]]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def test_compute_kline_metrics_none() -> None:
    out = compute_kline_metrics(None, "2026-11-20")
    assert out["bars"] == 0
    assert out["close"] is None
    assert out["avg_amount_20d"] is None


def test_compute_kline_metrics_basic() -> None:
    rows = [
        {"timestamps": pd.Timestamp("2026-10-26"), "close": 10.0, "volume": 1000.0, "amount": 10000.0},
        {"timestamps": pd.Timestamp("2026-10-27"), "close": 10.5, "volume": 0.0, "amount": 0.0},
        {"timestamps": pd.Timestamp("2026-10-28"), "close": 11.0, "volume": 2000.0, "amount": 22000.0},
    ]
    out = compute_kline_metrics(_kline_df(rows), "2026-11-20")
    assert out["bars"] == 3
    assert out["last_date"] == "2026-10-28"
    assert out["close"] == 11.0
    assert out["avg_amount_20d"] == pytest.approx(32000.0 / 3)
    assert out["suspension_days_30d"] == 1


def test_compute_kline_metrics_truncates_to_date() -> None:
    rows = [
        {"timestamps": pd.Timestamp("2026-11-18"), "close": 10.0, "volume": 1000.0, "amount": 10000.0},
        {"timestamps": pd.Timestamp("2026-11-21"), "close": 12.0, "volume": 1000.0, "amount": 12000.0},
    ]
    out = compute_kline_metrics(_kline_df(rows), "2026-11-20")
    assert out["bars"] == 1
    assert out["close"] == 10.0


# ── evaluate_ticker ─────────────────────────────────────────────────────


def _metrics(**kw) -> TickerMetrics:
    base: dict[str, object] = {
        "ticker": "sh.600519",
        "name": "贵州茅台",
        "bars": 200,
        "last_date": "2026-11-20",
        "close": 100.0,
        "avg_amount_20d": 100_000_000.0,
        "suspension_days_30d": 0,
        "market_cap_yi": 200.0,
        "pe_ttm": 20.0,
        "pe_percentile_5y": 20.0,
        "pb": 3.0,
        "turnover": 1.0,
        "listing_days": 1000,
        "net_profit_3y_all_positive": True,
        "operating_cashflow_3y_sum_positive": True,
        "reasons": [],
    }
    base.update(kw)
    return TickerMetrics(**base)  # type: ignore[arg-type]


def test_evaluate_ticker_passes() -> None:
    assert evaluate_ticker(_metrics(), "2026-11-20", UniverseRules()) == []


def test_evaluate_ticker_st() -> None:
    assert "st" in evaluate_ticker(_metrics(name="*ST 飞乐"), "2026-11-20", UniverseRules())


def test_evaluate_ticker_new_listing() -> None:
    assert "new_listing" in evaluate_ticker(
        _metrics(listing_days=10), "2026-11-20", UniverseRules()
    )


def test_evaluate_ticker_suspended() -> None:
    assert "suspended" in evaluate_ticker(
        _metrics(suspension_days_30d=10), "2026-11-20", UniverseRules()
    )


def test_evaluate_ticker_stale() -> None:
    assert "stale" in evaluate_ticker(
        _metrics(last_date="2026-11-10"), "2026-11-20", UniverseRules()
    )


def test_evaluate_ticker_low_price() -> None:
    assert "low_price" in evaluate_ticker(_metrics(close=0.5), "2026-11-20", UniverseRules())


def test_evaluate_ticker_low_market_cap() -> None:
    assert "low_market_cap" in evaluate_ticker(
        _metrics(market_cap_yi=10.0), "2026-11-20", UniverseRules()
    )


def test_evaluate_ticker_low_liquidity() -> None:
    assert "low_liquidity" in evaluate_ticker(
        _metrics(avg_amount_20d=10_000_000.0), "2026-11-20", UniverseRules()
    )


def test_evaluate_ticker_require_market_cap_missing() -> None:
    assert "low_market_cap" in evaluate_ticker(
        _metrics(market_cap_yi=None),
        "2026-11-20",
        UniverseRules(require_market_cap=True),
    )


def test_evaluate_ticker_no_data() -> None:
    assert evaluate_ticker(_metrics(bars=0, close=None), "2026-11-20", UniverseRules()) == [
        "no_data"
    ]


# ── apply_universe_filter ───────────────────────────────────────────────


def test_apply_universe_filter_missing_snapshot_returns_original(monkeypatch) -> None:
    monkeypatch.setattr(uf_snapshot, "load_universe", lambda *a, **k: None)
    out = apply_universe_filter(["sh.600519", "sz.000858"], "2026-11-20", label="t")
    assert out == ["sh.600519", "sz.000858"]


def test_apply_universe_filter_keeps_universe(monkeypatch) -> None:
    fake_snapshot = {
        "date": "2026-11-20",
        "universe": ["sh.600519", "sz.000858", "sh.600036"],
        "rejected": {"st": ["sh.600001"], "low_liquidity": ["sz.000002"]},
    }
    monkeypatch.setattr(uf_snapshot, "load_universe", lambda *a, **k: fake_snapshot)
    out = apply_universe_filter(
        ["sh.600519", "sz.000002", "sh.600001", "sh.600036", "hk.00700"],
        "2026-11-20",
        label="t",
        keep_hk=True,
    )
    assert out == ["sh.600519", "sh.600036", "hk.00700"]


def test_apply_universe_filter_drops_hk_when_keep_hk_false(monkeypatch) -> None:
    fake_snapshot = {"date": "2026-11-20", "universe": ["sh.600519"], "rejected": {}}
    monkeypatch.setattr(uf_snapshot, "load_universe", lambda *a, **k: fake_snapshot)
    out = apply_universe_filter(
        ["sh.600519", "hk.00700"], "2026-11-20", label="t", keep_hk=False
    )
    assert out == ["sh.600519"]


def test_apply_universe_filter_matches_bare_code(monkeypatch) -> None:
    """快照里带前缀 sh.600519，传入裸码 600519 也能命中。"""
    fake_snapshot = {"date": "2026-11-20", "universe": ["sh.600519"], "rejected": {}}
    monkeypatch.setattr(uf_snapshot, "load_universe", lambda *a, **k: fake_snapshot)
    out = apply_universe_filter(["600519"], "2026-11-20", label="t")
    assert out == ["600519"]


# ── consume_universe（L3 快照单一真源）──────────────────────────────────


def test_consume_universe_missing_snapshot_returns_original(monkeypatch) -> None:
    """快照缺失时回退 apply_universe_filter，原样返回。"""
    monkeypatch.setattr(uf_snapshot, "_read_snapshot", lambda *a, **k: None)
    out = consume_universe(["sh.600519", "sz.000858"], "2026-11-20", label="t")
    assert out == ["sh.600519", "sz.000858"]


def test_consume_universe_keeps_universe(monkeypatch) -> None:
    fake_snapshot = {
        "date": "2026-11-20",
        "universe": ["sh.600519", "sz.000858", "sh.600036"],
        "rejected": {"st": ["sh.600001"], "low_liquidity": ["sz.000002"]},
    }
    monkeypatch.setattr(uf_snapshot, "_read_snapshot", lambda *a, **k: fake_snapshot)
    out = consume_universe(
        ["sh.600519", "sz.000002", "sh.600001", "sh.600036", "hk.00700"],
        "2026-11-20",
        label="t",
        keep_hk=True,
    )
    assert out == ["sh.600519", "sh.600036", "hk.00700"]


def test_consume_universe_drops_hk_when_keep_hk_false(monkeypatch) -> None:
    fake_snapshot = {"date": "2026-11-20", "universe": ["sh.600519"], "rejected": {}}
    monkeypatch.setattr(uf_snapshot, "_read_snapshot", lambda *a, **k: fake_snapshot)
    out = consume_universe(
        ["sh.600519", "hk.00700"], "2026-11-20", label="t", keep_hk=False
    )
    assert out == ["sh.600519"]


def test_consume_universe_matches_bare_code(monkeypatch) -> None:
    """快照里带前缀 sh.600519，传入裸码 600519 也能命中。"""
    fake_snapshot = {"date": "2026-11-20", "universe": ["sh.600519"], "rejected": {}}
    monkeypatch.setattr(uf_snapshot, "_read_snapshot", lambda *a, **k: fake_snapshot)
    out = consume_universe(["600519"], "2026-11-20", label="t")
    assert out == ["600519"]


# ── resolve_universe_file / load_universe_tickers ───────────────────────


def test_resolve_universe_file_env_override(monkeypatch, tmp_path) -> None:
    custom = tmp_path / "universe_20261120.json"
    monkeypatch.setenv("TRADING_KRONO_UNIVERSE_FILE", str(custom))
    assert resolve_universe_file("2026-11-20") == custom


def test_resolve_universe_file_default_convention(monkeypatch) -> None:
    monkeypatch.delenv("TRADING_KRONO_UNIVERSE_FILE", raising=False)
    assert resolve_universe_file("2026-11-20") == uf.universe_path("2026-11-20")


def test_load_universe_tickers_missing_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(uf_snapshot, "_read_snapshot", lambda *a, **k: None)
    assert load_universe_tickers("2026-11-20") is None


def test_load_universe_tickers_returns_universe(monkeypatch) -> None:
    monkeypatch.setattr(
        uf_snapshot,
        "_read_snapshot",
        lambda *a, **k: {"date": "2026-11-20", "universe": ["sh.600519", "sz.000858"]},
    )
    assert load_universe_tickers("2026-11-20") == ["sh.600519", "sz.000858"]


# ── 财务指标抓取（缓存优先 + 并发） ─────────────────────────────────────────


class _FakeFinancialCache:
    """最小财务缓存替身：记录读写，命中即返回预置数据。"""

    def __init__(self, hits: dict[str, dict]) -> None:
        self._hits = hits
        self.set_calls: list[tuple[str, str, dict]] = []

    def get_financial(self, ticker: str, date_str: str) -> dict | None:
        return self._hits.get(ticker)

    def set_financial(self, ticker: str, date_str: str, data: dict) -> None:
        self.set_calls.append((ticker, date_str, data))

    def get_financial_core(self, ticker: str) -> dict | None:
        return None

    def set_financial_core(self, ticker: str, data: dict) -> None:
        return None


def test_fetch_one_financial_cache_hit_skips_akshare(monkeypatch) -> None:
    """缓存命中且估值字段完整时直接返回，不触发 akshare import。"""
    monkeypatch.delitem(sys.modules, "akshare", raising=False)
    complete = {
        "pe_ttm": 15.0, "pb": 2.0, "pcf_ttm": 5.0, "ps_ttm": 3.0,
        "pe_percentile_5y": 40.0, "pb_percentile_5y": 30.0,
    }
    cache = _FakeFinancialCache({"sh.600519": complete})
    ticker, data = uf._fetch_one_financial("sh.600519", "2026-12-03", cache=cache)
    assert ticker == "sh.600519"
    assert data == complete
    assert "akshare" not in sys.modules


def test_fetch_one_financial_partial_hit_backfills_valuation(
    monkeypatch,
) -> None:
    """命中缓存但缺估值字段（盘中预热只写了财报段）→ 仅补估值段并写回。"""
    import scripts.universe_filter as uf_mod

    fake_ak = MagicMock()
    fake_ak.stock_value_em.return_value = _make_val_df()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(uf_financial, "_fetch_yjbb_batch", lambda: {})

    partial = {"roe_single_period": 20.0, "dividend_3y_consecutive": True}
    cache = _FakeFinancialCacheWithWrites({"sh.600519": partial})

    ticker, data = uf_mod._fetch_one_financial(
        "sh.600519", "2026-12-03", cache=cache
    )

    assert data["pe_ttm"] == 15.0  # 估值段已补
    assert data["roe_single_period"] == 20.0  # 财报段保留
    # 仅补估值段：未重复抓取财报/分红
    fake_ak.stock_financial_analysis_indicator.assert_not_called()
    fake_ak.stock_history_dividend_detail.assert_not_called()
    # 合并结果写回缓存
    assert len(cache.set_calls) == 1
    assert cache.set_calls[0][2]["pe_ttm"] == 15.0


def test_fetch_one_financial_core_hit_skips_mult_period(monkeypatch) -> None:
    """core 缓存命中且报告期一致 → 财报段复用，跳过多期财务/分红抓取。"""
    import scripts.universe_filter as uf_mod

    fake_ak = MagicMock()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(
        uf_financial, "_fetch_yjbb_batch",
        lambda: {
            "600519": {
                "roe": 24.0, "operating_cashflow": 8.0,
                "industry": "白酒Ⅱ", "report_period": "20260930",
            }
        },
    )

    class _CoreCache(_FakeFinancialCacheWithWrites):
        def get_financial_core(self, ticker: str) -> dict | None:
            return {
                "debt_to_asset": 30.0,
                "roe_median_5y_10y": 20.0,
                "net_profit_3y_all_positive": True,
                "operating_cashflow_3y_sum_positive": True,
                "dividend_3y_consecutive": True,
                "report_period": "20260930",
                "industry": "白酒Ⅱ",
            }

    cache = _CoreCache()
    ticker, data = uf_mod._fetch_one_financial(
        "sh.600519", "2026-12-03", cache=cache
    )

    # core 字段已复用
    assert data["roe_median_5y_10y"] == 20.0
    assert data["net_profit_3y_all_positive"] is True
    assert data["dividend_3y_consecutive"] is True
    # 多期财务/分红抓取被跳过
    fake_ak.stock_financial_analysis_indicator.assert_not_called()
    fake_ak.stock_history_dividend_detail.assert_not_called()
    # yjbb 单期字段仍写入
    assert data["roe_single_period"] == 24.0


def test_fetch_one_financial_core_period_mismatch_refetches(
    monkeypatch,
) -> None:
    """core 报告期戳不一致（新报告期）→ 不命中，重新抓取并覆盖写回 core。"""
    import scripts.universe_filter as uf_mod

    fake_ak = MagicMock()
    fake_ak.stock_value_em.return_value = _make_val_df()
    fake_ak.stock_financial_analysis_indicator.return_value = _make_fin_df()
    fake_ak.stock_history_dividend_detail.return_value = _make_div_df()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(
        uf_financial, "_fetch_yjbb_batch",
        lambda: {
            "600519": {
                "roe": 24.0, "operating_cashflow": 8.0,
                "industry": "白酒Ⅱ", "report_period": "20261231",
            }
        },
    )

    class _StaleCoreCache(_FakeFinancialCacheWithWrites):
        def get_financial_core(self, ticker: str) -> dict | None:
            # 旧报告期条目
            return {
                "debt_to_asset": 30.0,
                "roe_median_5y_10y": 20.0,
                "net_profit_3y_all_positive": True,
                "operating_cashflow_3y_sum_positive": True,
                "dividend_3y_consecutive": True,
                "report_period": "20260930",
            }

    cache = _StaleCoreCache()
    ticker, data = uf_mod._fetch_one_financial(
        "sh.600519", "2026-12-03", cache=cache
    )

    # 报告期不一致 → 重新抓取
    fake_ak.stock_financial_analysis_indicator.assert_called_once()
    assert data["roe_median_5y_10y"] == 12.0  # 来自 _make_fin_df
    # core 已覆盖写回新报告期
    assert len(cache.core_set_calls) == 1
    assert cache.core_set_calls[0][1]["report_period"] == "20261231"


def test_fetch_one_financial_skip_valuation(monkeypatch) -> None:
    """include_valuation=False（盘中预热）时不抓估值段。"""
    import scripts.universe_filter as uf_mod

    fake_ak = MagicMock()
    fake_ak.stock_value_em.return_value = _make_val_df()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(uf_financial, "_fetch_yjbb_batch", lambda: {})

    cache = _FakeFinancialCacheWithWrites()
    ticker, data = uf_mod._fetch_one_financial(
        "sh.600519", "2026-12-03", cache=cache, include_valuation=False
    )

    fake_ak.stock_value_em.assert_not_called()
    assert "pe_ttm" not in data


def test_fetch_financial_metrics_empty() -> None:
    assert uf._fetch_financial_metrics([], "2026-12-03") == {}


def test_fetch_financial_metrics_serial_parallel_consistency(monkeypatch) -> None:
    """串行与并发路径结果一致。"""
    tickers = [f"sh.60000{i}" for i in range(8)]
    expected = {t: {"pe_ttm": float(i)} for i, t in enumerate(tickers)}

    def fake_one(ticker: str, date_str: str, cache: object = None) -> tuple[str, dict]:
        return ticker, expected[ticker]

    monkeypatch.setattr(uf_financial, "_fetch_one_financial", fake_one)
    serial = uf._fetch_financial_metrics(tickers, "2026-12-03", workers=1)
    parallel = uf._fetch_financial_metrics(tickers, "2026-12-03", workers=4)
    assert serial == parallel == expected


def test_financial_workers_env_override(monkeypatch) -> None:
    """并发度由 UNIVERSE_FINANCIAL_WORKERS 控制，非法值回退默认。"""
    monkeypatch.setenv("UNIVERSE_FINANCIAL_WORKERS", "8")
    assert uf._financial_workers() == 8
    monkeypatch.setenv("UNIVERSE_FINANCIAL_WORKERS", "99")
    assert uf._financial_workers() == 16  # 上限 16
    monkeypatch.setenv("UNIVERSE_FINANCIAL_WORKERS", "0")
    assert uf._financial_workers() == 1  # 下限 1
    monkeypatch.setenv("UNIVERSE_FINANCIAL_WORKERS", "abc")
    assert uf._financial_workers() == 2  # 非法值回退默认


# ── _fetch_one_financial 行业写入 ──────────────────────────────────────


class _FakeFinancialCacheWithWrites:
    """记录 set_financial 调用并返回预置缓存命中。"""

    def __init__(self, hits: dict[str, dict] | None = None) -> None:
        self._hits = hits or {}
        self.set_calls: list[tuple[str, str, dict]] = []
        self.core_set_calls: list[tuple[str, dict]] = []

    def get_financial(self, ticker: str, date_str: str) -> dict | None:
        return self._hits.get(ticker)

    def set_financial(self, ticker: str, date_str: str, data: dict) -> None:
        self.set_calls.append((ticker, date_str, dict(data)))

    def get_financial_core(self, ticker: str) -> dict | None:
        return None

    def set_financial_core(self, ticker: str, data: dict) -> None:
        self.core_set_calls.append((ticker, dict(data)))


def _make_empty_df() -> pd.DataFrame:
    return pd.DataFrame()


def _make_val_df() -> pd.DataFrame:
    return pd.DataFrame([{"PE(TTM)": 15.0, "市净率": 2.0, "市现率": 5.0, "市销率": 3.0}])


def _make_fin_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "资产负债率(%)": 45.0,
                "净资产收益率(%)": 12.0,
                "扣除非经常性损益后的净利润(元)": 1_000_000_000.0,
                "每股经营性现金流(元):": 1.0,
            }
        ]
    )


def _make_div_df() -> pd.DataFrame:
    return pd.DataFrame([{"分红公告日期": "2023-05-01"}])


def test_fetch_one_financial_writes_industry_to_cache(
    monkeypatch,
) -> None:
    """akshare 返回数据且 baostock 返回行业时，industry 被写入 data 并缓存。"""
    import scripts.universe_filter as uf_mod

    # akshare 未安装会导致直接返回 {}，需预置 fake akshare
    fake_ak = MagicMock()
    fake_ak.stock_value_em.return_value = _make_val_df()
    fake_ak.stock_financial_analysis_indicator.return_value = _make_fin_df()
    fake_ak.stock_history_dividend_detail.return_value = _make_div_df()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)

    cache = _FakeFinancialCacheWithWrites()

    # mock query_stock_industry 返回金融行业代码
    monkeypatch.setattr(uf_financial, "query_stock_industry", lambda code: "J66货币金融服务")

    ticker, data = uf_mod._fetch_one_financial("sh.600036", "2026-12-03", cache=cache)

    assert ticker == "sh.600036"
    # industry 被写入返回的 data
    assert data.get("industry") == "J66货币金融服务"
    # 同一份 data（含 industry）写回持久化缓存
    assert len(cache.set_calls) == 1
    _, _, written_data = cache.set_calls[0]
    assert written_data.get("industry") == "J66货币金融服务"


def test_fetch_one_financial_no_industry_when_baostock_none(
    monkeypatch,
) -> None:
    """baostock 返回 None 时，data 不含 industry，仍正常缓存其他指标。"""
    import scripts.universe_filter as uf_mod

    fake_ak = MagicMock()
    fake_ak.stock_value_em.return_value = _make_val_df()
    fake_ak.stock_financial_analysis_indicator.return_value = _make_fin_df()
    fake_ak.stock_history_dividend_detail.return_value = _make_div_df()
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)

    cache = _FakeFinancialCacheWithWrites()

    monkeypatch.setattr(uf_financial, "query_stock_industry", lambda code: None)

    ticker, data = uf_mod._fetch_one_financial("sh.600519", "2026-12-03", cache=cache)

    assert ticker == "sh.600519"
    assert "industry" not in data
    assert data.get("pe_ttm") == 15.0
    assert len(cache.set_calls) == 1
