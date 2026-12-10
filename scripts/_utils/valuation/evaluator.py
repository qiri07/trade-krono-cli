"""scripts._utils.valuation.evaluator — 单只股票完整估值评估入口。"""

from __future__ import annotations

from .calculators import (
    _safe_float,
    calc_ddm_price,
    calc_graham_price,
    calc_pe_median_price,
    calc_valuation_score,
)
from .models import ValuationResult


def evaluate_valuation(
    ticker: str,
    name: str,
    current_price: float,
    pe_ttm: float | None,
    pb: float | None,
    roe: float | None,
    pe_percentile: float | None,
    pb_percentile: float | None = None,
    eps_ttm: float | None = None,
    book_value_per_share: float | None = None,
    dividend_yield: float | None = None,
    growth_rate: float | None = None,
) -> ValuationResult:
    """对单只股票进行完整估值评估，计算建议买入价。

    Parameters
    ----------
    ticker : str
        股票代码（6位数字）
    name : str
        股票名称
    current_price : float
        当前价格
    pe_ttm : float | None
        PE_TTM
    pb : float | None
        PB
    roe : float | None
        ROE（%）
    pe_percentile : float | None
        PE 历史分位（0-100）
    pb_percentile : float | None
        PB 历史分位（0-100），可选
    eps_ttm : float | None
        EPS TTM（用于 Graham 公式）
    book_value_per_share : float | None
        每股净资产（用于 Graham 公式上限约束）
    dividend_yield : float | None
        股息率（%），可选
    growth_rate : float | None
        预期增长率（%），默认 5%

    Returns
    -------
    ValuationResult
        完整的估值评估结果
    """
    result = ValuationResult(
        ticker=ticker,
        name=name,
        current_price=current_price,
        pe_ttm=pe_ttm,
        pb=pb,
        roe=roe,
        dividend_yield=dividend_yield,
        eps_ttm=eps_ttm,
        book_value_per_share=book_value_per_share,
        pe_percentile=pe_percentile,
        pb_percentile=pb_percentile,
        graham_price=None,
        pe_median_price=None,
        dcf_price=None,
        combined_price=None,
        safety_margin_pct=None,
        upside_pct=None,
        valuation_score=50.0,
        conclusion="",
        methods_used=[],
        notes="",
    )

    # 1. Graham 公式估值
    gr_growth = _safe_float(growth_rate)
    graham = calc_graham_price(eps_ttm, book_value_per_share, gr_growth)
    if graham is not None and graham > 0:
        result.graham_price = graham
        result.methods_used.append("graham")

    # 2. PE 历史分位估值
    pe_median = calc_pe_median_price(current_price, pe_ttm, pe_percentile)
    if pe_median is not None and pe_median > 0:
        result.pe_median_price = pe_median
        result.methods_used.append("pe_median")

    # 3. DDM 股息折现（仅适用于有股息的公司）
    if dividend_yield is not None and dividend_yield > 0 and current_price > 0:
        div_per_share = current_price * dividend_yield / 100
        ddm = calc_ddm_price(div_per_share, required_return=0.10, growth_rate=0.03)
        if ddm is not None and ddm > 0:
            result.dcf_price = ddm
            result.methods_used.append("ddm")

    # 4. 综合建议买入价
    prices = [
        p for p in [result.graham_price, result.pe_median_price, result.dcf_price] if p is not None
    ]
    if prices:
        # 取各方法的保守值（最低）作为建议买入价
        result.combined_price = round(min(prices), 2)
        # 不低于当前价的 70%（防止极端保守）
        result.combined_price = max(result.combined_price, current_price * 0.7)

    # 5. 安全边际
    if result.combined_price is not None and current_price > 0:
        result.safety_margin_pct = round(
            (result.combined_price - current_price) / current_price * 100, 1
        )
        result.upside_pct = result.safety_margin_pct

    # 6. 综合评分
    result.valuation_score, result.methods_used = calc_valuation_score(
        pe_ttm=pe_ttm,
        pb=pb,
        pe_percentile=pe_percentile,
        roe=roe,
        dividend_yield=dividend_yield,
    )

    # 7. 文字结论
    result.conclusion = _build_valuation_conclusion(result)
    result.notes = _build_valuation_notes(result)

    return result


def _build_valuation_conclusion(r: ValuationResult) -> str:
    """生成估值评估文字结论。"""
    parts: list[str] = []

    # PE 分位判断
    if r.pe_percentile is not None:
        if r.pe_percentile < 20:
            parts.append(f"PE分位{r.pe_percentile:.0f}%，历史低估区间")
        elif r.pe_percentile < 40:
            parts.append(f"PE分位{r.pe_percentile:.0f}%，略低于中位")
        elif r.pe_percentile < 60:
            parts.append(f"PE分位{r.pe_percentile:.0f}%，合理区间")
        else:
            parts.append(f"PE分位{r.pe_percentile:.0f}%，历史偏高")

    # PB 判断
    if r.pb is not None and r.pb > 0:
        if r.pb < 1:
            parts.append(f"PB={r.pb:.2f}，破净")
        elif r.pb < 2:
            parts.append(f"PB={r.pb:.2f}，合理偏低")
        else:
            parts.append(f"PB={r.pb:.2f}，偏高")

    # ROE 判断
    if r.roe is not None and r.roe > 0:
        if r.roe >= 20:
            parts.append(f"ROE={r.roe:.1f}%，优秀")
        elif r.roe >= 15:
            parts.append(f"ROE={r.roe:.1f}%，良好")

    # 综合评分
    score = r.valuation_score
    if score >= 70:
        label = "🟢 低估值，具备安全边际"
    elif score >= 50:
        label = "🟡 合理估值，观望为主"
    else:
        label = "🔴 高估值，谨慎介入"
    parts.append(f"估值评分{score:.0f}分 {label}")

    return "；".join(parts) if parts else "数据不足，无法评估"


def _build_valuation_notes(r: ValuationResult) -> str:
    """生成估值备注说明。"""
    notes_parts: list[str] = []

    if r.methods_used:
        method_map = {
            "graham": "Graham公式",
            "pe_median": "PE历史分位",
            "ddm": "DDM股息折现",
        }
        notes_parts.append(f"定价方法：{'+'.join(method_map.get(m, m) for m in r.methods_used)}")

    if r.pe_ttm is not None and r.pe_ttm > 0:
        notes_parts.append(f"PE_TTM={r.pe_ttm:.1f}")
    if r.pb is not None and r.pb > 0:
        notes_parts.append(f"PB={r.pb:.2f}")
    if r.roe is not None and r.roe > 0:
        notes_parts.append(f"ROE={r.roe:.1f}%")

    return "；".join(notes_parts) if notes_parts else "无"
