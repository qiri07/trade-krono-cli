"""scripts._utils.valuation.batch — 批量估值评估工具。"""

from __future__ import annotations

from .evaluator import evaluate_valuation


def batch_evaluate(
    stocks: list[dict],
) -> list:
    """批量对股票列表进行估值评估。

    Parameters
    ----------
    stocks : list[dict]
        每只股票需包含以下字段：
          - ticker : str（6位代码）
          - name : str
          - current_price : float
          - pe_ttm : float | None
          - pb : float | None
          - roe : float | None
          - pe_percentile : float | None
          - eps_ttm : float | None（可选）
          - book_value_per_share : float | None（可选）
          - dividend_yield : float | None（可选）

    Returns
    -------
    list
        估值评估结果列表（元素为 ValuationResult）
    """
    results: list = []
    for s in stocks:
        r = evaluate_valuation(
            ticker=s["ticker"],
            name=s.get("name", ""),
            current_price=s["current_price"],
            pe_ttm=s.get("pe_ttm"),
            pb=s.get("pb"),
            roe=s.get("roe"),
            pe_percentile=s.get("pe_percentile"),
            eps_ttm=s.get("eps_ttm"),
            book_value_per_share=s.get("book_value_per_share"),
            dividend_yield=s.get("dividend_yield"),
            growth_rate=s.get("growth_rate"),
        )
        results.append(r)
    return results
