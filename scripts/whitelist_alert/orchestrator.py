from __future__ import annotations

import time

from loguru import logger

from scripts._utils import load_metadata_index, market_key
from scripts.daily_analysis.whitelist import _get_merged_whitelist
from trade_krono_cli.cli_commands._core_helpers import _load_env

from .cashflow import _check_cash_flow
from .constants import (
    CASH_FLOW_MIN_YI,
    DEBT_TO_ASSET_MAX,
    MIN_AVG_AMOUNT_20D_YI,
    MIN_MARKET_CAP_YI,
    PB_MAX,
    PE_MAX,
    PE_MIN,
)
from .financial import _load_financial
from .industry import _get_industry_code, _is_financial_by_fallback
from .kline import _check_price_and_kline
from .liquidity import _check_liquidity_and_market_cap
from .models import StockAlert
from .st import _is_st
from .ticker import _get_name, _normalize_ticker, _to_thscode


def analyze_whitelist(
    tickers_str: str | None = None,
    date_str: str | None = None,
    *,
    check_cash_flow: bool = True,
) -> dict[str, StockAlert]:
    """对白名单逐只做异常检测，返回 {ticker: StockAlert}。

    Parameters
    ----------
    tickers_str : str | None
        逗号分隔的股票代码；None 时使用合并白名单（静态 + 巴菲特动态）。
    date_str : str | None
        分析日期，用于 K 线截断；None 时不截断。
    check_cash_flow : bool
        是否调用实时接口查询现金流（需 API Key，无则跳过）。
    """
    _load_env()

    raw = tickers_str or _get_merged_whitelist()
    codes = [c.strip() for c in raw.split(",") if c.strip()]
    # 白名单分析仅处理沪深 A 股：归一化后只保留市场键为 "a" 的标的，
    # 显式剔除北交所、港股与 ETF（ETF 由 etf_history_sync.py 独立拉取，不入选股）。
    codes = [_normalize_ticker(c) for c in codes]
    codes = [t for t in codes if market_key(t) == "a"]

    metadata = load_metadata_index()

    results: dict[str, StockAlert] = {}
    financial_skipped: list[str] = []  # 金融股中因行业原因跳过资产负债率检查的
    for code in codes:
        ticker = _normalize_ticker(code)
        name = _get_name(ticker)

        alerts: list[str] = []

        # ── 财务指标（来自 financial_cache） ──
        fin, industry_from_cache = _load_financial(ticker)
        pe = fin.get("pe_ttm")
        pb = fin.get("pb")
        roe = fin.get("roe")
        debt_to_asset = fin.get("debt_to_asset")

        # ── 行业分类（申万一级行业分流） ──
        # 优先使用缓存中的行业，缺失再调 baostock 并回写缓存；
        # baostock 查询失效时，再用兜底规则（已知代码/名称关键词）识别金融股，
        # 避免金融股误按资产负债率 > 80% 告警。
        industry_code = industry_from_cache or _get_industry_code(ticker)
        is_financial = _is_financial_by_fallback(ticker, name, industry_code)
        if is_financial:
            financial_skipped.append(ticker)

        # 1. PE 异常
        if pe is not None and (pe < PE_MIN or pe > PE_MAX):
            alerts.append(f"PE={pe:.2f} (超出[0, 50])")

        # 8. PB 异常
        if pb is not None and (pb < 0 or pb > PB_MAX):
            alerts.append(f"PB={pb:.2f} (异常: <0 或 >{PB_MAX:.0f})")

        # 9. ROE 为负（持续亏损）
        if roe is not None and roe < 0:
            alerts.append(f"ROE={roe:.2f}% (< 0, 亏损)")

        # 10. 资产负债率过高（仅非金融股检查；金融股负债率天然较高，不纳入此告警）
        if (
            not is_financial
            and debt_to_asset is not None
            and debt_to_asset > DEBT_TO_ASSET_MAX
        ):
            alerts.append(f"资产负债率={debt_to_asset:.2f}% (> {DEBT_TO_ASSET_MAX:.0f}%)")

        # 2. ST / *ST / 退市
        if _is_st(ticker, metadata):
            alerts.append("ST/*ST/退市")

        # 3. 经营现金流净额 < 1 亿元
        cash_flow_yi: float | None = None
        if check_cash_flow:
            thscode = _to_thscode(code)
            cash_flow_yi = _check_cash_flow(thscode)
            if cash_flow_yi is not None and cash_flow_yi < CASH_FLOW_MIN_YI:
                alerts.append(f"经营现金流净额={cash_flow_yi:.2f}亿 (< 1亿)")
            time.sleep(0.05)  # 避免过于频繁地调用实时接口

        # ── 行情/K 线指标 ──
        close, pct_change, suspended, volume_zero, limit_up, limit_down = (
            _check_price_and_kline(ticker, date_str=date_str)
        )

        # 6. 涨停
        if limit_up:
            alerts.append(f"涨停 (涨幅={pct_change:.2f}%)" if pct_change is not None else "涨停")

        # 7. 跌停
        if limit_down:
            alerts.append(f"跌停 (跌幅={pct_change:.2f}%)" if pct_change is not None else "跌停")

        # 4. 停牌、5. 最新成交量为 0
        if suspended:
            alerts.append("停牌")
        if volume_zero:
            alerts.append("最新成交量为0")

        # 11. 流动性不足、12. 市值过小
        avg_amount_yi, market_cap_yi = _check_liquidity_and_market_cap(ticker)
        if avg_amount_yi is not None and avg_amount_yi < MIN_AVG_AMOUNT_20D_YI:
            alerts.append(
                f"近20日日均成交额={avg_amount_yi:.2f}亿 (< {MIN_AVG_AMOUNT_20D_YI:.0f}亿)"
            )
        if market_cap_yi is not None and market_cap_yi < MIN_MARKET_CAP_YI:
            alerts.append(
                f"总市值={market_cap_yi:.2f}亿 (< {MIN_MARKET_CAP_YI:.0f}亿)"
            )

        results[ticker] = StockAlert(
            ticker=ticker,
            name=name,
            alerts=alerts,
            pe=pe,
            pb=pb,
            roe=roe,
            debt_to_asset=debt_to_asset,
            cash_flow_yi=cash_flow_yi,
            pct_change=pct_change,
            close=close,
            avg_amount_20d_yi=avg_amount_yi,
            market_cap_yi=market_cap_yi,
            suspended=suspended,
            volume_zero=volume_zero,
            limit_up=limit_up,
            limit_down=limit_down,
            industry_code=industry_code,
            is_financial=is_financial,
        )
        if alerts:
            logger.warning(f"🚨 告警 {ticker} {name}: {' | '.join(alerts)}")
        else:
            logger.debug(f"✅ 正常 {ticker} {name}")

    if financial_skipped:
        logger.info(
            f"ℹ️  金融股已跳过资产负债率检查（共 {len(financial_skipped)} 只）: "
            + ", ".join(financial_skipped)
        )

    return results
