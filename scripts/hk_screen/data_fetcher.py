"""scripts.hk_screen.data_fetcher — 港股数据获取（兼容 shim）。

纯逻辑已拆至 ``scripts._utils.hk_screen.data_fetcher`` 包：

- models        — HKRawData、TRADING_DAYS_PER_YEAR
- indicators    — 技术/流动性指标计算
- fetch         — 股票列表 / K 线 / 元数据加载
- snapshot      — 实时快照兜底

本模块保留 ``scripts.hk_screen.data_fetcher`` 导入路径，所有公开名称与
私有 monkeypatch 绑定名（``_compute_technical_indicators`` 等）均重新导出，
现有 ``from scripts.hk_screen.data_fetcher import ...`` 及
``patch.object(scripts.hk_screen.data_fetcher, "...")`` 不做任何改动即可继续工作。

数据优先级（修复后）：

1. 本地 K 线缓存（``pipeline_cache.db`` → ``kline_cache``）计算技术/流动性指标；
2. 本地元数据缓存（``pipeline_cache.db`` → ``hk_metadata``）提供 PE/PB/市值/财务指标；
3. 仅当以上仍缺关键字段且 ``live_fallback=True`` 时，才回退 akshare 实时快照。
"""

from __future__ import annotations

from typing import Any  # K 线/元数据/快照值类型混杂（float/int/bool/str/None），Any 为合理

import pandas as pd
from loguru import logger

from scripts._utils import expected_trading_day
from scripts._utils.hk_screen.data_fetcher import (  # noqa: F401
    TRADING_DAYS_PER_YEAR,  # noqa: F401
    HKRawData,
    compute_technical_indicators,
    fetch_hk_spot_map,
    get_hk_connect_stocks,
    get_hk_stock_list_from_akshare,  # noqa: F401
    get_hk_stock_list_from_cache,  # noqa: F401
    listing_days_from,
    load_hk_kline_from_cache,
    load_hk_metadata,
    safe_float,
)
from scripts.hk_screen.screener import HKScreenResult

__all__ = [
    "HKRawData",
    "TRADING_DAYS_PER_YEAR",
    "fetch_hk_raw_data",
    "get_hk_connect_stocks",
    "get_hk_stock_list_from_akshare",
    "get_hk_stock_list_from_cache",
    "load_hk_metadata",
    "raw_to_screen_result",
    # 私有 monkeypatch 绑定名（供 tests 兼容）
    "_compute_technical_indicators",
    "_fetch_hk_spot_map",
    "_listing_days_from",
    "_load_hk_kline_from_cache",
    "_safe_float",
]

# ── 私有 monkeypatch 绑定名（向子模块委托，保持对 tests 的兼容契约）──────────

_compute_technical_indicators = compute_technical_indicators
_fetch_hk_spot_map = fetch_hk_spot_map
_listing_days_from = listing_days_from
_load_hk_kline_from_cache = load_hk_kline_from_cache
_safe_float = safe_float


def fetch_hk_raw_data(
    tickers: list[str],
    hk_connect_stocks: set[str] | None = None,
    date: str | None = None,
    live_fallback: bool = True,
) -> list[HKRawData]:
    """批量获取港股原始筛选数据。

    Args:
        tickers: 港股 ticker 列表。
        hk_connect_stocks: 港股通标的集合；``None`` 表示未知。缺省时自动获取。
        date: 分析日期 ``YYYY-MM-DD``；``None`` 使用最近交易日。
        live_fallback: 本地仍缺名称/PE/市值时是否回退实时快照。

    Returns:
        与 ``tickers`` 同序的 :class:`HKRawData` 列表。
    """
    end_date = date or expected_trading_day()

    if hk_connect_stocks is None:
        hk_connect_stocks = get_hk_connect_stocks()

    logger.info(f"📊 加载港股 K 线缓存（分析日期 {end_date}）...")
    kline_map = _load_hk_kline_from_cache(tickers)
    logger.info(f"✅ 本地缓存命中 {len(kline_map)} 只港股 K 线数据")

    logger.info("📊 加载本地港股元数据（hk_metadata）...")
    meta_map = load_hk_metadata(tickers)
    logger.info(f"✅ 本地元数据命中 {len(meta_map)} 只港股")

    name_map: dict[str, str] = {}
    try:
        from scripts.stock_name_cache import open_name_cache, resolve_stock_names

        conn = open_name_cache()
        try:
            name_map = resolve_stock_names(conn, tickers)
        finally:
            conn.close()
    except Exception as e:  # 名称缓存非关键路径，失败不阻断
        logger.debug(f"读取股票名称缓存失败: {e}")

    spot_map: dict[str, Any] = {}
    if live_fallback:
        need_live = any(
            not (meta_map.get(t, {}).get("name") or name_map.get(t))
            or (
                meta_map.get(t, {}).get("pe_ttm") is None
                and meta_map.get(t, {}).get("market_cap") is None
            )
            for t in tickers
        )
        if need_live:
            spot_map = _fetch_hk_spot_map()

    results: list[HKRawData] = []
    for i, ticker in enumerate(tickers, 1):
        symbol = ticker.replace("hk.", "")
        meta = meta_map.get(ticker, {})
        kline_df = kline_map.get(ticker)
        tech = _compute_technical_indicators(kline_df, end_date) if kline_df is not None else {}

        # 上市天数：元数据 listing_date 优先，其次 K 线首日
        listing_days = meta.get("listing_days")
        if listing_days is None and meta.get("listing_date"):
            try:
                listing_days = int(
                    (pd.Timestamp(end_date) - pd.Timestamp(meta["listing_date"])).days
                )
            except (ValueError, TypeError):
                listing_days = None
        if listing_days is None:
            listing_days = _listing_days_from(kline_df, end_date)

        # 港股通：元数据优先，其次传入集合，最后未知
        if meta.get("is_hk_connect") is not None:
            is_hk_connect: bool | None = bool(meta["is_hk_connect"])
        elif hk_connect_stocks is not None:
            is_hk_connect = ticker in hk_connect_stocks
        else:
            is_hk_connect = None

        market_cap = meta.get("market_cap")
        turnover_rate_12m = meta.get("turnover_rate_12m_avg")
        if turnover_rate_12m is None and market_cap and tech.get("avg_amount_12m"):
            # 换手率近似：近 12 个月日均成交额 / 总市值（%）
            turnover_rate_12m = tech["avg_amount_12m"] / market_cap * 100.0

        def _pick(
            key: str, _meta: dict[str, Any] = meta, _tech: dict[str, Any] = tech
        ) -> Any:
            """元数据优先，缺失时回退技术指标（绑定当前循环变量）。"""
            value = _meta.get(key)
            return value if value is not None else _tech.get(key)

        raw = HKRawData(
            ticker=ticker,
            name=str(meta.get("name") or name_map.get(ticker) or ""),
            sector=str(meta.get("industry") or ""),
            industry=str(meta.get("industry") or ""),
            price=_pick("price"),
            market_cap=market_cap,
            pe_ttm=meta.get("pe_ttm"),
            pb=meta.get("pb"),
            dividend_yield=meta.get("dividend_yield"),
            turnover_20d_avg=_pick("turnover_20d_avg"),
            turnover_rate_12m_avg=turnover_rate_12m,
            listing_date=meta.get("listing_date"),
            listing_days=listing_days,
            is_hk_connect=is_hk_connect,
            is_hkd=meta.get("is_hkd"),
            is_common_stock=meta.get("is_common_stock"),
            suspension_days_30d=_pick("suspension_days_30d"),
            has_risk_warning=meta.get("has_risk_warning"),
            debt_to_asset=meta.get("debt_to_asset"),
            non_gaap_profit_2y=meta.get("non_gaap_profit_2y"),
            clean_audit_2y=meta.get("clean_audit_2y"),
            operating_cashflow_3y=meta.get("operating_cashflow_3y"),
            revenue_growth_3y=meta.get("revenue_growth_3y"),
            gross_margin=meta.get("gross_margin"),
            avg_roe_3y=meta.get("avg_roe_3y"),
            top_shareholder_pct=meta.get("top_shareholder_pct"),
            max_drawdown_12m=_pick("max_drawdown_12m"),
            rights_issues_12m=meta.get("rights_issues_12m"),
            drawdown_from_high=_pick("drawdown_from_high"),
            single_day_spike_1y=_pick("single_day_spike_1y"),
            dividend_3y=meta.get("dividend_3y"),
            payout_ratio=meta.get("payout_ratio"),
            annualized_volatility_12m=_pick("annualized_volatility_12m"),
            fcf_to_net_profit=meta.get("fcf_to_net_profit"),
        )

        # 实时快照兜底（只补仍为空的字段）
        row_data = spot_map.get(symbol)
        if row_data is not None:
            if not raw.name:
                raw.name = str(row_data.get("中文名称") or "")
            if raw.price is None:
                raw.price = _safe_float(row_data.get("最新价"))
            if raw.market_cap is None:
                raw.market_cap = _safe_float(row_data.get("总市值"))
            if raw.pe_ttm is None:
                raw.pe_ttm = _safe_float(row_data.get("市盈率"))
            if raw.pb is None:
                raw.pb = _safe_float(row_data.get("市净率"))
            if raw.dividend_yield is None:
                raw.dividend_yield = _safe_float(row_data.get("股息率"))
            if raw.turnover_20d_avg is None:
                raw.turnover_20d_avg = _safe_float(row_data.get("成交额"))

        results.append(raw)
        if i % 500 == 0:
            logger.info(f"  已处理 {i}/{len(tickers)} 只港股...")

    logger.info(f"✅ 完成 {len(results)} 只港股原始数据获取")
    return results


def raw_to_screen_result(raw: HKRawData) -> HKScreenResult:
    """把 :class:`HKRawData` 转为 :class:`HKScreenResult`（同名字段直传）。"""
    return HKScreenResult(
        ticker=raw.ticker,
        name=raw.name,
        sector=raw.sector,
        industry=raw.industry,
        market_cap=raw.market_cap,
        pe_ttm=raw.pe_ttm,
        pb=raw.pb,
        dividend_yield=raw.dividend_yield,
        turnover_20d_avg=raw.turnover_20d_avg,
        turnover_rate_12m_avg=raw.turnover_rate_12m_avg,
        listing_days=raw.listing_days,
        is_hk_connect=raw.is_hk_connect,
        is_hkd=raw.is_hkd,
        is_common_stock=raw.is_common_stock,
        suspension_days_30d=raw.suspension_days_30d,
        has_risk_warning=raw.has_risk_warning,
        debt_to_asset=raw.debt_to_asset,
        non_gaap_profit_2y=raw.non_gaap_profit_2y,
        clean_audit_2y=raw.clean_audit_2y,
        operating_cashflow_3y=raw.operating_cashflow_3y,
        revenue_growth_3y=raw.revenue_growth_3y,
        gross_margin=raw.gross_margin,
        avg_roe_3y=raw.avg_roe_3y,
        top_shareholder_pct=raw.top_shareholder_pct,
        max_drawdown_12m=raw.max_drawdown_12m,
        rights_issues_12m=raw.rights_issues_12m,
        price=raw.price,
        drawdown_from_high=raw.drawdown_from_high,
        single_day_spike_1y=raw.single_day_spike_1y,
        dividend_3y=raw.dividend_3y,
        payout_ratio=raw.payout_ratio,
        annualized_volatility_12m=raw.annualized_volatility_12m,
        fcf_to_net_profit=raw.fcf_to_net_profit,
    )
