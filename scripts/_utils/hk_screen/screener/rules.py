"""scripts._utils.hk_screen.screener.rules — 规则判定逻辑。

从 screener.py 拆分，负责单只股票的规则逐条评估与统计。
"""

from __future__ import annotations

from scripts._utils.hk_screen.screener.models import HKScreenResult, RuleVerdict
from scripts.hk_screen.constants import (
    HK_ABNORMAL_RULES,
    HK_FUNDAMENTAL_RULES,
    HK_LIQUIDITY_RULES,
    HK_TRADE_RULES,
)


def count_passed_rules(
    result: HKScreenResult,
    require_hk_connect: bool = False,
) -> RuleVerdict:
    """统计通过/失败/未知的规则数量。

    Args:
        result: 待检查的股票结果。
        require_hk_connect: 是否把港股通资格作为硬性规则。为 ``False`` 时
            该规则**完全不计入**（既不通过也不未知），避免白送一条「通过」。

    Returns:
        :class:`RuleVerdict`，含通过数、已评估数、未知数与失败原因。
    """
    verdict = RuleVerdict()

    def _check(condition: bool | None, reason: str) -> None:
        """condition: True=通过, False=失败, None=数据缺失未知。"""
        if condition is None:
            verdict.unknown += 1
            return
        verdict.evaluated += 1
        if condition:
            verdict.passed += 1
        else:
            verdict.fail_reasons.append(reason)

    def _check_value(
        value: float | int | None,
        threshold: float | int,
        op: str,
        reason: str,
    ) -> None:
        """阈值比较；``value`` 为 None 时记未知。"""
        if value is None:
            verdict.unknown += 1
            return
        if op == ">=":
            condition = value >= threshold
        elif op == "<=":
            condition = value <= threshold
        elif op == ">":
            condition = value > threshold
        elif op == "<":
            condition = value < threshold
        elif op == "==":
            condition = value == threshold
        else:
            raise ValueError(f"未知操作符: {op}")
        _check(condition, reason)

    # ── 交易规则 ───────────────────────────────────────────────────────
    if require_hk_connect:
        _check(result.is_hk_connect, "不在港股通清单（或清单获取失败）")
    _check(result.is_hkd, "非港币计价")
    _check_value(
        result.listing_days,
        HK_TRADE_RULES["min_listing_days"],
        ">=",
        f"上市时长不足{HK_TRADE_RULES['min_listing_days']}天",
    )
    _check(result.is_common_stock, "非普通股标的")
    _check_value(
        result.suspension_days_30d,
        HK_TRADE_RULES["max_suspension_days_30d"],
        "<=",
        f"近30日停牌天数超{HK_TRADE_RULES['max_suspension_days_30d']}天",
    )
    _check(
        None if result.has_risk_warning is None else not result.has_risk_warning,
        "存在监管风险警示",
    )

    # ── 流动性与市值 ───────────────────────────────────────────────────
    _check_value(
        result.turnover_20d_avg,
        HK_LIQUIDITY_RULES["min_avg_turnover_20d"],
        ">=",
        f"近20日日均成交额低于{HK_LIQUIDITY_RULES['min_avg_turnover_20d']:.0f}港元",
    )
    _check_value(
        result.turnover_rate_12m_avg,
        HK_LIQUIDITY_RULES["min_avg_turnover_rate_12m"],
        ">=",
        f"近12个月日均换手率低于{HK_LIQUIDITY_RULES['min_avg_turnover_rate_12m']}%",
    )
    _check_value(
        result.market_cap,
        HK_LIQUIDITY_RULES["min_market_cap"],
        ">=",
        f"总市值低于{HK_LIQUIDITY_RULES['min_market_cap'] / 1e8:.0f}亿港元",
    )

    # ── 财务基本面 ─────────────────────────────────────────────────────
    _check(result.non_gaap_profit_2y, "近2年扣非盈利非正")
    _check(result.clean_audit_2y, "近2年审计意见非标准无保留")
    _check_value(
        result.debt_to_asset,
        HK_FUNDAMENTAL_RULES["max_debt_to_asset"],
        "<=",
        f"资产负债率超{HK_FUNDAMENTAL_RULES['max_debt_to_asset']:.0%}",
    )
    _check(result.operating_cashflow_3y, "近3年经营现金流累计非正")
    _check(result.revenue_growth_3y, "近3年营收连续负增长")
    _check_value(
        result.gross_margin,
        HK_FUNDAMENTAL_RULES["min_gross_margin"],
        ">=",
        f"主业毛利率低于{HK_FUNDAMENTAL_RULES['min_gross_margin']:.0%}",
    )
    _check_value(
        result.avg_roe_3y,
        HK_FUNDAMENTAL_RULES["min_avg_roe_3y"],
        ">=",
        f"近3年平均ROE低于{HK_FUNDAMENTAL_RULES['min_avg_roe_3y']:.0%}",
    )

    # ── 庄股与异常 ─────────────────────────────────────────────────────
    _check_value(
        result.top_shareholder_pct,
        HK_ABNORMAL_RULES["max_top_shareholder_concentration"],
        "<=",
        f"第一大股东+一致行动人持股超{HK_ABNORMAL_RULES['max_top_shareholder_concentration']:.0%}",
    )
    _check_value(
        result.max_drawdown_12m,
        HK_ABNORMAL_RULES["max_drawdown_12m"],
        "<=",
        f"近12个月最大回撤超{HK_ABNORMAL_RULES['max_drawdown_12m']:.0%}",
    )
    _check_value(
        result.rights_issues_12m,
        HK_ABNORMAL_RULES["max_rights_issues_12m"],
        "<=",
        f"近12个月供股/合股次数超{HK_ABNORMAL_RULES['max_rights_issues_12m']}次",
    )
    _check_value(
        result.price,
        HK_ABNORMAL_RULES["min_price"],
        ">=",
        f"最新股价低于{HK_ABNORMAL_RULES['min_price']}港元",
    )
    _check_value(
        result.drawdown_from_high,
        HK_ABNORMAL_RULES["max_drawdown_from_high"],
        "<=",
        f"相对历史高点跌幅超{HK_ABNORMAL_RULES['max_drawdown_from_high']:.0%}",
    )
    _check_value(
        result.single_day_spike_1y,
        HK_ABNORMAL_RULES["max_single_day_spike_1y"],
        "<=",
        f"近1年无基本面支撑单日涨幅超{HK_ABNORMAL_RULES['max_single_day_spike_1y']:.0%}",
    )

    return verdict


__all__ = [
    "count_passed_rules",
]
