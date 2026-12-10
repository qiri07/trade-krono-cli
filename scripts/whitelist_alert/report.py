from __future__ import annotations

from .constants import (
    CASH_FLOW_MIN_YI,
    DEBT_TO_ASSET_MAX,
    MIN_AVG_AMOUNT_20D_YI,
    MIN_MARKET_CAP_YI,
    PB_MAX,
    PE_MAX,
    PE_MIN,
)
from .models import StockAlert
from .state import _now_str


def build_report(results: dict[str, StockAlert]) -> str:
    """把检测结果渲染为可读文本报告。"""
    lines: list[str] = []
    lines.append(f"📋 白名单异常监控报告 — {_now_str()}")
    lines.append(f"共检查 {len(results)} 只股票")

    alert_stocks = {t: r for t, r in results.items() if r.has_alert}
    if alert_stocks:
        lines.append(f"⚠️ 异常股票 {len(alert_stocks)} 只：")
        for ticker in sorted(alert_stocks):
            r = alert_stocks[ticker]
            change_tag = f" [{r.change}]" if r.change else ""
            lines.append(
                f"  • {ticker} {r.name}{change_tag}: " + " | ".join(r.alerts)
            )
    else:
        lines.append("✅ 无异常，所有白名单股票均正常")

    # 简要分项统计
    pe_abnormal = [
        t
        for t, r in results.items()
        if r.pe is not None and (r.pe < PE_MIN or r.pe > PE_MAX)
    ]
    pb_abnormal = [
        t
        for t, r in results.items()
        if r.pb is not None and (r.pb < 0 or r.pb > PB_MAX)
    ]
    roe_negative = [t for t, r in results.items() if r.roe is not None and r.roe < 0]
    debt_high = [
        t
        for t, r in results.items()
        if r.debt_to_asset is not None
        and r.debt_to_asset > DEBT_TO_ASSET_MAX
        and not r.is_financial
    ]
    st_stocks = [t for t, r in results.items() if "ST/*ST/退市" in r.alerts]
    cf_abnormal = [
        t
        for t, r in results.items()
        if r.cash_flow_yi is not None and r.cash_flow_yi < CASH_FLOW_MIN_YI
    ]
    limit_up_stocks = [t for t, r in results.items() if r.limit_up]
    limit_down_stocks = [t for t, r in results.items() if r.limit_down]
    suspended = [t for t, r in results.items() if r.suspended]
    vol_zero = [t for t, r in results.items() if r.volume_zero]
    low_liquidity = [
        t
        for t, r in results.items()
        if r.avg_amount_20d_yi is not None and r.avg_amount_20d_yi < MIN_AVG_AMOUNT_20D_YI
    ]
    small_cap = [
        t
        for t, r in results.items()
        if r.market_cap_yi is not None and r.market_cap_yi < MIN_MARKET_CAP_YI
    ]

    lines.append("")
    lines.append("📊 分项统计：")
    lines.append(f"  PE异常(<0或>50)：{len(pe_abnormal)} 只 → {', '.join(pe_abnormal) or '无'}")
    lines.append(f"  PB异常(<0或>100)：{len(pb_abnormal)} 只 → {', '.join(pb_abnormal) or '无'}")
    lines.append(f"  ROE为负（亏损）：{len(roe_negative)} 只 → {', '.join(roe_negative) or '无'}")
    lines.append(f"  资产负债率>80%：{len(debt_high)} 只 → {', '.join(debt_high) or '无'}")
    financial_skip_list = [t for t, r in results.items() if r.is_financial]
    if financial_skip_list:
        lines.append(
            f"  资产负债率>80%（金融股跳过）：{len(financial_skip_list)} 只 → "
            + ", ".join(financial_skip_list)
        )
    lines.append(f"  ST/*ST/退市：{len(st_stocks)} 只 → {', '.join(st_stocks) or '无'}")
    lines.append(f"  经营现金流净额<1亿：{len(cf_abnormal)} 只 → {', '.join(cf_abnormal) or '无'}")
    lines.append(f"  涨停：{len(limit_up_stocks)} 只 → {', '.join(limit_up_stocks) or '无'}")
    lines.append(f"  跌停：{len(limit_down_stocks)} 只 → {', '.join(limit_down_stocks) or '无'}")
    lines.append(f"  停牌：{len(suspended)} 只 → {', '.join(suspended) or '无'}")
    lines.append(f"  最新成交量为0：{len(vol_zero)} 只 → {', '.join(vol_zero) or '无'}")
    lines.append(f"  流动性不足(<50亿/20日)：{len(low_liquidity)} 只 → {', '.join(low_liquidity) or '无'}")
    lines.append(f"  市值过小(<20亿)：{len(small_cap)} 只 → {', '.join(small_cap) or '无'}")

    return "\n".join(lines)
