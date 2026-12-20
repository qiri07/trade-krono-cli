"""测试 BaiduFinanceProvider — 百度股市通数据源（历史估值数据）。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

akshare_available = pytest.importorskip("akshare", reason="akshare not installed")

import trade_krono_cli.data_providers.baidu_provider as bdpmod  # noqa: E402
from trade_krono_cli.data_providers.baidu_provider import (  # noqa: E402
    BaiduFinanceProvider,
)


class TestBaiduFinanceProvider:
    @pytest.fixture
    def provider(self) -> BaiduFinanceProvider:
        bdpmod._metadata_cache.clear()
        return BaiduFinanceProvider()

    def test_name_and_supports(self, provider) -> None:
        assert provider.name == "baidu"
        assert provider.supports_kline is False
        assert provider.supports_quote is False
        assert provider.supports_metadata is True

    def test_ticker_conversion(self, provider) -> None:
        assert provider._ticker_to_code("sh.600519") == "600519"
        assert provider._ticker_to_code("sz.000001") == "000001"
        assert provider._ticker_to_code("600519") == "600519"

    def test_fetch_kline_returns_none(self, provider) -> None:
        assert provider.fetch_kline("sh.600519", "2026-01-01", "2026-12-15") is None

    def test_fetch_quote_returns_none(self, provider) -> None:
        assert provider.fetch_quote("sh.600519") is None

    def test_fetch_metadata_maps_fields(self, provider) -> None:
        """fetch_metadata 应从百度估值序列中提取 PE/PB/市值。"""
        pe_df = pd.DataFrame({"date": ["2026-12-14", "2026-12-15"], "value": [19.5, 19.84]})
        pb_df = pd.DataFrame({"date": ["2026-12-14", "2026-12-15"], "value": [6.9, 6.95]})
        mc_df = pd.DataFrame({"date": ["2026-12-14", "2026-12-15"], "value": [17500.0, 17857.37]})

        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.side_effect = [pe_df, pb_df, mc_df]

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            meta = provider.fetch_metadata("sh.600519")

        assert meta is not None
        assert meta.ticker == "sh.600519"
        assert meta.source == "baidu"
        assert meta.pe_ttm == 19.84
        assert meta.pb == 6.95

    def test_fetch_metadata_returns_none_when_all_empty(self, provider) -> None:
        """所有指标拉取失败时应返回 None。"""
        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.return_value = pd.DataFrame(
            {"date": [], "value": []},
        )

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            assert provider.fetch_metadata("sh.600519") is None

    def test_fetch_metadata_uses_cache(self, provider) -> None:
        """第二次调用应命中缓存，不重复拉取。"""
        pe_df = pd.DataFrame({"date": ["2026-12-15"], "value": [19.84]})
        pb_df = pd.DataFrame({"date": ["2026-12-15"], "value": [6.95]})
        mc_df = pd.DataFrame({"date": ["2026-12-15"], "value": [17857.37]})

        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.side_effect = [pe_df, pb_df, mc_df]

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            meta1 = provider.fetch_metadata("sh.600519")
            meta2 = provider.fetch_metadata("sh.600519")

        assert meta1 is not None
        assert meta2 is not None
        assert meta1.pe_ttm == meta2.pe_ttm
        # 第二次调用不应再调 API
        assert mock_ak.stock_zh_valuation_baidu.call_count == 3

    def test_fetch_valuation_history(self, provider) -> None:
        """fetch_valuation_history 应返回历史估值序列。"""
        df = pd.DataFrame(
            {
                "date": ["2026-12-13", "2026-12-14", "2026-12-15"],
                "value": [19.5, 19.6, 19.84],
            },
        )
        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.return_value = df

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            history = provider.fetch_valuation_history("sh.600519", "市盈率(TTM)", "近一年")

        assert history is not None
        assert len(history) == 3
        assert history[0] == ("2026-12-13", 19.5)
        assert history[-1] == ("2026-12-15", 19.84)

    def test_fetch_valuation_history_returns_none_on_failure(self, provider) -> None:
        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.side_effect = RuntimeError("network error")

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            assert provider.fetch_valuation_history("sh.600519") is None

    def test_fetch_metadata_batch(self, provider) -> None:
        """批量获取应逐票调用 fetch_metadata。"""
        pe_df = pd.DataFrame({"date": ["2026-12-15"], "value": [19.84]})
        pb_df = pd.DataFrame({"date": ["2026-12-15"], "value": [6.95]})
        mc_df = pd.DataFrame({"date": ["2026-12-15"], "value": [17857.37]})

        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.side_effect = [pe_df, pb_df, mc_df] * 2

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            results = provider.fetch_metadata_batch(["sh.600519", "sz.000001"])

        assert "sh.600519" in results
        assert "sz.000001" in results
        assert results["sh.600519"].pe_ttm == 19.84

    def test_health_check(self, provider) -> None:
        df = pd.DataFrame({"date": ["2026-12-15"], "value": [19.84]})
        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.return_value = df

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            assert provider.health_check() is True

    def test_health_check_failure(self, provider) -> None:
        mock_ak = MagicMock()
        mock_ak.stock_zh_valuation_baidu.side_effect = RuntimeError("network error")

        with patch.object(BaiduFinanceProvider, "_ak", mock_ak):
            assert provider.health_check() is False
