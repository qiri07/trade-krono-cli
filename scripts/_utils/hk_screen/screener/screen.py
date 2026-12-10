"""scripts._utils.hk_screen.screener.screen — 筛选执行、质量分、格式化与摘要。

从 screener.py 拆分，负责：
- screen_hk_stocks: 批量执行规则判定并返回通过者
- compute_quality_score: 质量加分得分（仅用于排序）
- normalize_dividend_yield: 股息率归一化
- print_screen_summary: 打印筛选摘要
- fmt_pe / fmt_roe / fmt_cap: 安全格式化工具
"""

from __future__ import annotations

from loguru import logger

from scripts._utils.hk_screen.screener.models import HKScreenResult
from scripts._utils.hk_screen.screener.rules import count_passed_rules
from scripts.hk_screen.constants import HK_QUALITY_RULES


def normalize_dividend_yield(value: float | None) -> float | None:
    """把股息率统一为比例（``0.04`` = 4%）。

    数据源可能返回百分数（``1.56`` 表示 1.56%）或比例（``0.0156``），
    按「大于 1 视为百分数」归一化。

    Args:
        value: 原始股息率。

    Returns:
        比例形式的股息率；``None`` 或 NaN 返回 ``None``。
    """
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    # 使用简单的 NaN 检查避免 pandas 依赖
    if v != v:  # NaN check
        return None
    if v > 1.0:
        v = v / 100.0
    return v


def compute_quality_score(result: HKScreenResult) -> float:
    """计算质量加分得分（0-100），仅用于排序，不参与硬过滤。

    评分项（合计 100）：
    - 近 3 年连续派息 15
    - 派息比率在 (0, 100%] 10
    - 股息率 >= 4% 15
    - 年化波动率 <= 30% 15
    - FCF/净利润 >= 80% 15
    - PE(TTM) <= 15 得 20；15 < PE <= 25 得 10

    Args:
        result: 筛选结果。

    Returns:
        0-100 的质量分。
    """
    score = 0.0

    if result.dividend_3y:
        score += 15.0

    if result.payout_ratio is not None and 0.0 < result.payout_ratio <= 1.0:
        score += 10.0

    yield_ratio = normalize_dividend_yield(result.dividend_yield)
    if yield_ratio is not None and yield_ratio >= HK_QUALITY_RULES["min_dividend_yield_ttm"]:
        score += 15.0

    if (
        result.annualized_volatility_12m is not None
        and result.annualized_volatility_12m <= HK_QUALITY_RULES["max_annualized_volatility_12m"]
    ):
        score += 15.0

    if (
        result.fcf_to_net_profit is not None
        and result.fcf_to_net_profit >= HK_QUALITY_RULES["min_fcf_to_net_profit"]
    ):
        score += 15.0

    if result.pe_ttm is not None and 0 < result.pe_ttm <= HK_QUALITY_RULES["max_pe_ttm"]:
        score += 20.0
    elif result.pe_ttm is not None and HK_QUALITY_RULES["max_pe_ttm"] < result.pe_ttm <= 25.0:
        score += 10.0

    return min(score, 100.0)


def fmt_pe(val: float | None) -> str:
    """安全格式化 PE_TTM（None/NaN -> ``N/A``）。"""
    if val is None:
        return "N/A"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return "N/A"
    if v != v:  # NaN check
        return "N/A"
    return f"{v:.1f}"


def fmt_roe(val: float | None) -> str:
    """安全格式化 ROE（None/NaN -> ``N/A``）。"""
    if val is None:
        return "N/A"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return "N/A"
    if v != v:  # NaN check
        return "N/A"
    return f"{v:.1%}"


def fmt_cap(val: float | None) -> str:
    """安全格式化总市值（港元 -> 亿）。"""
    if val is None:
        return "N/A"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return "N/A"
    if v != v:  # NaN check
        return "N/A"
    return f"{v / 1e8:.0f}亿"


def screen_hk_stocks(
    results: list[HKScreenResult],
    min_pass_rate: float = 1.0,
    require_hk_connect: bool = False,
    min_coverage: float = 0.0,
) -> list[HKScreenResult]:
    """执行规则判定并返回通过者（按质量分降序）。

    Args:
        results: 待筛选列表（会被就地写入 ``pass_count`` / ``passed`` 等字段）。
        min_pass_rate: 已评估规则的最小通过比例（1.0 = 全通过）。
        require_hk_connect: 是否强制港股通资格。
        min_coverage: 数据完整度门槛（已评估 / 全部规则）。``0`` 表示不限制。

    Returns:
        通过的股票列表，按质量分、通过数降序排列。
    """
    passed_results: list[HKScreenResult] = []

    for r in results:
        verdict = count_passed_rules(r, require_hk_connect=require_hk_connect)
        r.pass_count = verdict.passed
        r.total_rules = verdict.evaluated
        r.unknown_count = verdict.unknown
        r.coverage = verdict.coverage
        r.fail_reasons = verdict.fail_reasons

        r.passed = verdict.pass_rate >= min_pass_rate and verdict.coverage >= min_coverage
        if r.passed:
            passed_results.append(r)

    passed_results.sort(
        key=lambda r: (
            -compute_quality_score(r),
            -r.pass_count,
            r.unknown_count,
            len(r.fail_reasons),
        )
    )
    return passed_results


def print_screen_summary(results: list[HKScreenResult]) -> None:
    """打印筛选摘要。

    注意：入参必须是**全量**筛选结果，函数内部自行统计通过数，
    否则通过率会恒为 100%。

    Args:
        results: 全量筛选结果（已由 :func:`screen_hk_stocks` 写入 ``passed``）。
    """
    total = len(results)
    passed = [r for r in results if r.passed]
    unknown_avg = sum(r.unknown_count for r in results) / total if total else 0.0
    coverage_avg = sum(r.coverage for r in results) / total if total else 0.0

    logger.info("=" * 60)
    logger.info("港股筛选结果摘要")
    logger.info("=" * 60)
    logger.info(f"候选股票总数: {total} 只")
    logger.info(f"通过筛选股票数: {len(passed)} 只")
    rate = len(passed) / total * 100 if total else 0.0
    logger.info(f"通过率: {rate:.1f}%")
    logger.info(f"数据完整度: 平均 {coverage_avg:.1%}（平均未知规则 {unknown_avg:.1f} 条）")
    logger.info("=" * 60)

    if passed:
        logger.info("\n前 10 名通过筛选的股票:")
        for i, r in enumerate(passed[:10], 1):
            logger.info(
                f"  {i:2d}. {r.ticker} {r.name:<20} "
                f"市值={fmt_cap(r.market_cap)} "
                f"PE={fmt_pe(r.pe_ttm)} "
                f"ROE={fmt_roe(r.avg_roe_3y)} "
                f"质量分={compute_quality_score(r):.0f} "
                f"通过规则={r.pass_count}/{r.total_rules} "
                f"未知={r.unknown_count}"
            )
    logger.info("=" * 60)


__all__ = [
    "normalize_dividend_yield",
    "compute_quality_score",
    "fmt_pe",
    "fmt_roe",
    "fmt_cap",
    "screen_hk_stocks",
    "print_screen_summary",
]
