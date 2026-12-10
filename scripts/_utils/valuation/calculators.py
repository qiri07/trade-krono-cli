"""scripts._utils.valuation.calculators — 估值定价计算器（Graham / PE 分位 / DDM / 综合评分）。"""

from __future__ import annotations

import math

# ── 行业类型判断 ───────────────────────────────────────────────────────────────

_FINANCIAL_KEYWORDS = ("银行", "保险", "证券", "基金", "信托", "金融", "租赁", "信贷")
_CYCLIC_KEYWORDS = ("铝业", "钢铁", "煤炭", "有色", "化工", "水泥", "玻璃", "航运", "石油")


def _is_financial(name: str) -> bool:
    return any(kw in name for kw in _FINANCIAL_KEYWORDS)


def _is_cyclic(name: str) -> bool:
    return any(kw in name for kw in _CYCLIC_KEYWORDS)


# ── 工具 ───────────────────────────────────────────────────────────────────────

def _safe_float(v: object) -> float | None:
    """把任意值转换为有限浮点数，失败或非法时返回 None。"""
    if v is None:
        return None
    try:
        f = float(v)  # type: ignore[arg-type]
        if f != f or abs(f) == float("inf") or math.isnan(f):
            return None
        return f
    except (ValueError, TypeError):
        return None


# ── 建议买入价计算模型 ──────────────────────────────────────────────────────────

def calc_graham_price(
    eps: float | None,
    book_value: float | None,
    growth_rate: float | None = None,
) -> float | None:
    """使用格雷厄姆公式计算内在价值。

    Graham 公式（保守型）：
      V = EPS × (8.5 + 2g)
      其中 g = 预期增长率(%)

    Parameters
    ----------
    eps : float | None
        每股收益 TTM
    book_value : float | None
        每股净资产（用于上限约束）
    growth_rate : float | None
        预期年增长率(%)，默认 5%

    Returns
    -------
    float | None
        内在价值，数据不足时返回 None
    """
    eps = _safe_float(eps)
    if eps is None or eps <= 0:
        return None

    g = _safe_float(growth_rate)
    if g is None:
        g = 5.0  # 默认增长率 5%
    g = max(g, 0)

    # 保守 Graham 公式：V = EPS × (8.5 + 2g)
    intrinsic = eps * (8.5 + 2 * g)

    # 约束：不超过每股净资产的 1.5 倍（防止高市盈率陷阱）
    bv = _safe_float(book_value)
    if bv is not None and bv > 0:
        intrinsic = min(intrinsic, bv * 1.5)

    return round(intrinsic, 2)


def calc_pe_median_price(
    current_price: float,
    pe_ttm: float | None,
    pe_percentile: float | None,
) -> float | None:
    """基于历史 PE 分位计算建议买入价。

    逻辑：以当前价反推历史中位 PE 对应的价格，作为合理买入区间。
    当前 PE 分位越低 → 历史中位对应价格越高 → 越有上涨空间。

    Parameters
    ----------
    current_price : float
        当前价格
    pe_ttm : float | None
        当前 PE_TTM
    pe_percentile : float | None
        当前 PE 在历史中的分位（0-100）

    Returns
    -------
    float | None
        建议买入价，数据不足时返回 None
    """
    pe = _safe_float(pe_ttm)
    if pe is None or pe <= 0:
        return None

    # 若 PE 分位 < 50%，说明当前低于历史中位，建议买入价高于当前价
    # 若 PE 分位 > 50%，说明当前高于历史中位，建议买入价低于当前价
    if pe_percentile is not None and pe_percentile > 0:
        median_pe_ratio = 50.0 / pe_percentile
    else:
        median_pe_ratio = 1.0  # 无分位数据，假设持平

    # 保守：限制最大涨幅不超过 20%
    ratio = min(median_pe_ratio, 1.2)
    suggested = current_price * ratio
    return round(suggested, 2)


def calc_ddm_price(
    dividend_per_share: float | None,
    required_return: float = 0.10,
    growth_rate: float = 0.03,
) -> float | None:
    """使用股息折现模型（DDM/Gordon Growth）计算内在价值。

    V = D1 / (r - g)
    其中 D1 = 下一年股息，r = 要求回报率，g = 永续增长率

    Parameters
    ----------
    dividend_per_share : float | None
        每股股息（年）
    required_return : float
        要求回报率（默认 10%）
    growth_rate : float
        永续增长率（默认 3%）

    Returns
    -------
    float | None
        内在价值，数据不足时返回 None
    """
    dps = _safe_float(dividend_per_share)
    if dps is None or dps <= 0:
        return None
    if growth_rate >= required_return:
        return None  # 增长率不低于要求回报，模型不适用
    d1 = dps * (1 + growth_rate)
    return round(d1 / (required_return - growth_rate), 2)


def calc_valuation_score(
    pe_ttm: float | None,
    pb: float | None,
    pe_percentile: float | None,
    roe: float | None,
    dividend_yield: float | None = None,
) -> tuple[float, list[str]]:
    """计算估值综合评分（0-100，越高越被低估）。

    评分维度：
      - PE 分位（40%权重）：越低分越高
      - PE 绝对值（25%权重，无分位时备用）
      - PB（30%权重）：越低分越高
      - ROE（20%权重）：越高越好
      - 股息率（10%权重）：越高越好

    Parameters
    ----------
    pe_ttm : float | None
        当前 PE_TTM
    pb : float | None
        当前 PB
    pe_percentile : float | None
        PE 历史分位（0-100）
    roe : float | None
        ROE（%）
    dividend_yield : float | None
        股息率（%）

    Returns
    -------
    tuple[float, list[str]]
        (综合评分 0-100, 使用的维度列表)
    """
    score = 50.0  # 中性起点
    used: list[str] = []

    # PE 分位评分（权重 40%）
    if pe_percentile is not None:
        pe_score = max(0.0, min(100.0, 100.0 - pe_percentile))
        score += pe_score * 0.4
        used.append("pe_percentile")
    elif pe_ttm is not None and pe_ttm > 0:
        # 无分位数据时，用 PE 绝对值打分（PE<10满分，PE>30零分）
        pe_score = max(0.0, min(100.0, (30 - pe_ttm) / 30 * 100))
        score += pe_score * 0.25
        used.append("pe_absolute")

    # PB 评分（权重 30%）
    if pb is not None and pb > 0:
        pb_score = max(0.0, min(100.0, (4 - pb) / 4 * 100))
        score += pb_score * 0.3
        used.append("pb")

    # ROE 评分（权重 20%）
    if roe is not None and roe > 0:
        roe_score = min(100.0, roe / 20 * 100)  # ROE=20% → 满分
        score += roe_score * 0.2
        used.append("roe")

    # 股息率评分（权重 10%）
    if dividend_yield is not None and dividend_yield > 0:
        div_score = min(100.0, dividend_yield / 5 * 100)  # 股息率5% → 满分
        score += div_score * 0.1
        used.append("dividend")

    return round(score, 1), used
