"""scripts.universe.screen — 股票池硬门槛与分行业财务筛选。

职责：
- 按行业关键词归阵营（_classify_industry_camp）
- 稳定盈利行业财务细筛（_eval_stable_screen）
- 重资产周期行业财务细筛（_eval_cycle_screen）
- 综合硬门槛判定（evaluate_ticker）
- 从元数据推算上市天数（_listing_days_from_meta）
"""

from __future__ import annotations

from datetime import datetime

from scripts._utils import ST_NAME_KEYWORDS, is_st_name

from .constants import (
    CYCLE_INDUSTRY_KEYWORDS,
    STABLE_INDUSTRY_KEYWORDS,
)
from .kline import _stale_days
from .models import TickerMetrics, UniverseRules


def _classify_industry_camp(industry: str | None) -> str | None:
    """根据行业名称关键词将股票归入稳定盈利 / 重资产周期 / 其他阵营。

    返回 "stable"、"cycle" 或 None（无法归类，视为 other，不做财务细筛）。
    """
    if not industry:
        return None
    ind = industry.lower()
    for kw in STABLE_INDUSTRY_KEYWORDS:
        if kw.lower() in ind:
            return "stable"
    for kw in CYCLE_INDUSTRY_KEYWORDS:
        if kw.lower() in ind:
            return "cycle"
    return None


def _eval_stable_screen(
    metrics: TickerMetrics,
    rules: UniverseRules,
) -> list[str]:
    """第一套：稳定盈利行业（消费、医药、公用、软件）。

    全部三条必须同时满足：
      - PE(TTM) < pe_max_stable 且 PE 近5年分位 < pe_percentile_max_stable
      - 扣非净利润连续 3 年为正
      - 经营现金流 / 净利润 > cfo_net_profit_min_stable
    """
    reasons: list[str] = []

    # 条件 1：PE 绝对值 + 历史分位
    pe_ok = False
    if metrics.pe_ttm is not None and metrics.pe_percentile_5y is not None:
        pe_ok = (
            metrics.pe_ttm < rules.pe_max_stable
            and metrics.pe_percentile_5y < rules.pe_percentile_max_stable
        )
    if not pe_ok:
        reasons.append("pe_stable_fail")

    # 条件 2：扣非净利连续 3 年为正
    if metrics.net_profit_3y_all_positive is not True:
        reasons.append("profit_stable_fail")

    # 条件 3：经营现金流 / 净利润 > 下限
    if metrics.operating_cashflow_3y_sum_positive is not True:
        # 无 CFO/净利数据或累计非正 → 不通过
        reasons.append("profit_stable_fail")

    return reasons


def _eval_cycle_screen(
    metrics: TickerMetrics,
    rules: UniverseRules,
) -> list[str]:
    """第二套：重资产周期行业（钢铁/煤炭/有色/航运/化工/地产/水泥）。

    否决项：近5-10年 ROE 中位数 < roe_median_exclude_cycle → 直接剔除（价值陷阱）。
    候选池判定：同时满足以下三条即进候选池：
      - PB < 1 且 PB 近5年分位 < 20%（资产底座安全边际）
      - 近 3 年经营现金流累计 > 0（排雷纸面利润）
      - 股息率(TTM) > 3% 且 连续 3 年分红（底部安全垫）

    PCF < 8 或 EV/EBITDA < 5、PS < 行业中位数、资产负债率 < 70%、ROE 中位数 > 5%
    作为参考指标，不作为硬门槛（PE 已从主筛降级为参考）。
    """
    reasons: list[str] = []

    # 否决项：长期 ROE 中位数太低 → 直接踢掉
    if (
        metrics.roe_median_5y_10y is not None
        and metrics.roe_median_5y_10y < rules.roe_median_exclude_cycle
    ):
        reasons.append("roe_too_low")
        return reasons

    # 候选池三条核心判定
    pb_ok = False
    if metrics.pb is not None and metrics.pb_percentile_5y is not None:
        pb_ok = (
            metrics.pb < rules.pb_max_cycle
            and metrics.pb_percentile_5y < rules.pb_percentile_max_cycle
        )
    cfo_ok = metrics.operating_cashflow_3y_sum_positive is True
    div_ok = metrics.dividend_3y_consecutive is True

    if not (pb_ok and cfo_ok and div_ok):
        reasons.append("cycle_screen_fail")

    return reasons


def evaluate_ticker(
    metrics: TickerMetrics,
    date_str: str,
    rules: UniverseRules,
    *,
    is_st: bool = False,
) -> list[str]:
    """按硬门槛逐条判定，返回剔除原因列表（空列表表示通过）。

    Args:
        metrics: 单只股票的指标（已含实时行情字段）。
        date_str: 分析日期（YYYY-MM-DD）。
        rules: 过滤阈值。
        is_st: 元数据标记的 ST（与名称关键词取并集）。

    Returns:
        剔除原因键列表，如 ``["new_listing", "low_liquidity"]``。
    """
    reasons: list[str] = []

    if metrics.bars <= 0 or metrics.close is None:
        reasons.append("no_data")
        return reasons

    if is_st or is_st_name(metrics.name, ST_NAME_KEYWORDS):
        reasons.append("st")

    # 次新判定只依据已知上市日期：元数据缺失（listing_days 为 None）时不得
    # 凭 K 线根数不足（bars < min_listing_bars）贸然判定为次新，否则缺少
    # ipo_date 的存量股票会被误剔除，导致前置股票池为空。
    if metrics.listing_days is not None and metrics.listing_days < rules.min_listing_days:
        reasons.append("new_listing")

    if metrics.suspension_days_30d > rules.max_suspension_days_30d:
        reasons.append("suspended")
    elif _stale_days(date_str, metrics.last_date) > rules.max_stale_calendar_days:
        reasons.append("stale")

    if metrics.close < rules.min_price:
        reasons.append("low_price")

    # ── 异常数据检测 ──────────────────────────────────────────────
    # pe_ttm 负值：PE 为负表示公司扣非后亏损
    if metrics.pe_ttm is not None and metrics.pe_ttm < 0:
        reasons.append("pe_negative")
    # roe 中位数负值：ROE 为负表示扣非后净利为负（持续亏损）
    if metrics.roe_median_5y_10y is not None and metrics.roe_median_5y_10y < 0:
        reasons.append("roe_negative")
    # 资产负债率越界：<0 或 >100 为非法值
    if metrics.debt_to_asset is not None and (metrics.debt_to_asset < 0 or metrics.debt_to_asset > 100):
        reasons.append("debt_to_asset_overflow")
    # avg_amount_20d 负值：成交额不应为负
    if metrics.avg_amount_20d is not None and metrics.avg_amount_20d < 0:
        reasons.append("avg_amount_negative")

    if metrics.market_cap_yi is not None:
        if metrics.market_cap_yi < rules.min_market_cap_yi:
            reasons.append("low_market_cap")
    elif rules.require_market_cap:
        reasons.append("low_market_cap")

    if (
        metrics.avg_amount_20d is not None
        and metrics.avg_amount_20d < rules.min_avg_amount_20d
    ):
        reasons.append("low_liquidity")

    # ── 分行业财务筛选（仅在启用且硬门槛已通过时执行）─────────────
    if not reasons and rules.enable_industry_screen:
        camp = _classify_industry_camp(metrics.industry)
        metrics.industry_camp = camp
        # 未知行业（camp is None）不做行业财务细筛，避免误剔除
        if camp == "stable":
            reasons.extend(_eval_stable_screen(metrics, rules))
        elif camp == "cycle":
            reasons.extend(_eval_cycle_screen(metrics, rules))

        # ── 股票健康度评分 ──────────────────────────────────────────────
    # 根据各项指标判定健康度，出现指定负值情况直接判定为 0 分
    # 否则保持满分 100
    score = 100.0

    # PE 负值：直接判定为 0 分
    if metrics.pe_ttm is not None and metrics.pe_ttm < 0 or metrics.roe_median_5y_10y is not None and metrics.roe_median_5y_10y < 0 or metrics.debt_to_asset is not None and (metrics.debt_to_asset < 0 or metrics.debt_to_asset > 100):
        score = 0.0
    # 现金流负值：直接判定为 0 分
    elif metrics.operating_cashflow_3y_sum_positive is False:
        score = 0.0
        reasons.append("cashflow_negative")
    # 最新净利润<1亿（10000万）：直接判定为 0 分
    elif metrics.net_profit is not None and metrics.net_profit < 100_000_000:
        score = 0.0
        reasons.append("net_profit_low")
    # 最新归母净利润<1亿（10000万）：直接判定为 0 分
    elif metrics.parent_net_profit is not None and metrics.parent_net_profit < 100_000_000:
        score = 0.0
        reasons.append("parent_net_profit_low")
    # 否则保持满分 100（无需额外扣分）

    score = max(0.0, min(100.0, score))
    metrics.health_score = score

    return reasons


def _listing_days_from_meta(meta: dict[str, object], date_str: str) -> int | None:
    """从元数据 ipo_date 推算上市自然日数（无 ipo_date 返回 None）。"""
    ipo = meta.get("ipo_date")
    if not isinstance(ipo, str) or not ipo.strip():
        return None
    try:
        return (datetime.strptime(date_str, "%Y-%m-%d") - datetime.strptime(ipo[:10], "%Y-%m-%d")).days
    except ValueError:
        return None
