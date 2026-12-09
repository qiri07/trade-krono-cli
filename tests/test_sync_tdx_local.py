"""tests for scripts.sync_tdx_local — A 股过滤与两阶段导入判定。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.sync_tdx_local import _is_a_share_ticker


class TestIsAShareTicker:
    """_is_a_share_ticker：仅沪深主板/创业板/科创板为 A 股。"""

    def test_sh_main_and_star(self) -> None:
        assert _is_a_share_ticker("sh.600519") is True
        assert _is_a_share_ticker("sh.601318") is True
        assert _is_a_share_ticker("sh.603259") is True
        assert _is_a_share_ticker("sh.605111") is True
        assert _is_a_share_ticker("sh.688981") is True
        assert _is_a_share_ticker("sh.689009") is True

    def test_sz_main_and_chinext(self) -> None:
        assert _is_a_share_ticker("sz.000001") is True
        assert _is_a_share_ticker("sz.002415") is True
        assert _is_a_share_ticker("sz.300750") is True
        assert _is_a_share_ticker("sz.301029") is True

    def test_exclude_etf_fund_bond_index(self) -> None:
        # ETF / 基金 / 债券
        assert _is_a_share_ticker("sh.510300") is False
        assert _is_a_share_ticker("sh.588000") is False
        assert _is_a_share_ticker("sz.159915") is False
        assert _is_a_share_ticker("sz.161725") is False
        assert _is_a_share_ticker("sh.110037") is False  # 可转债
        assert _is_a_share_ticker("sz.120001") is False  # 企业债
        # 指数
        assert _is_a_share_ticker("sh.000001") is False  # 上证指数
        assert _is_a_share_ticker("sz.399001") is False  # 深证成指
        assert _is_a_share_ticker("sz.399624") is False  # 深证指数
        assert _is_a_share_ticker("sh.880516") is False  # 板块指数

    def test_exclude_bj_and_unknown(self) -> None:
        assert _is_a_share_ticker("bj.920001") is False  # 北交所
        assert _is_a_share_ticker("hk.00700") is False
        assert _is_a_share_ticker("sh.700000") is False  # 沪市非 6 开头
