"""参考数据元数据模型与归一化（从 fetch_reference_data.py 拆分）。

包含 _StockMetadata TypedDict、_normalize_ticker_row、_safe_float 及相关常量。
"""

from __future__ import annotations

from typing import TypedDict

FETCH_PER_TICKER_TIMEOUT = 8  # 单只元数据拉取超时：8s 后快速放弃

# 同花顺 Fuyao API（用于 A 股股息率补计算：分红总额 / (PE_TTM × 净利润) × 100%）
_FUYAO_BASE = "https://fuyao.aicubes.cn"


class _StockMetadata(TypedDict, total=False):
    """单只股票元数据的字段契约（TypedDict）。

    所有字段均可选（total=False），因为不同数据源/阶段会逐步填充：
    - akshare 批量接口提供 ticker/name/pe_ttm/pb/dividend_yield
    - stock_individual_info_em 补全 industry/market_cap/ipo_date/is_st
    - Fuyao API 补全 dividend_yield + dividend_yield_source
    """

    ticker: str
    name: str
    industry: str | None
    pe_ttm: float | None
    pb: float | None
    dividend_yield: float | None
    market_cap: float | None
    ipo_date: str | None
    out_date: str | None
    is_st: bool
    source: str
    dividend_yield_source: str | None


def _normalize_ticker_row(
    code: str,
    name: str,
    pe_ttm_raw: object,
    pb_raw: object,
    *,
    source: str,
    dividend_yield_raw: object | None = None,
    industry: str | None = None,
    market_cap: float | None = None,
    ipo_date: str | None = None,
    out_date: str | None = None,
    is_st: bool = False,
) -> _StockMetadata | None:
    """将单只股票的原始行归一化为标准元数据 dict。

    负责添加交易所前缀（sh./sz.）、清洗数值字段、补全默认字段。
    北交所及非 6/0/3 开头代码将返回 None，调用方应跳过。

    Args:
        code: 6 位裸股票代码。
        name: 股票名称。
        pe_ttm_raw: PE_TTM 原始值。
        pb_raw: PB 原始值。
        source: 数据源标识，如 "akshare" / "eastmoney"。
        dividend_yield_raw: 股息率原始值，未提供时为 None。
        industry: 行业，未提供时为 None。
        market_cap: 总市值，未提供时为 None。
        ipo_date: 上市日期，未提供时为 None。
        out_date: 退市日期，未提供时为 None。
        is_st: 是否 ST，默认 False。

    Returns:
        标准化的元数据 dict；北交所/其他前缀时返回 None。
    """
    if not code:
        return None

    if code.startswith("6"):
        ticker = f"sh.{code}"
    elif code.startswith("0") or code.startswith("3"):
        ticker = f"sz.{code}"
    else:
        # 北交所等其他前缀，暂不处理
        return None

    def _to_float(v: object) -> float | None:
        if v in (None, "", "-", "None"):
            return None
        try:
            return float(str(v))
        except (ValueError, TypeError):
            return None

    return {
        "ticker": ticker,
        "name": name,
        "industry": industry,
        "pe_ttm": _to_float(pe_ttm_raw),
        "pb": _to_float(pb_raw),
        "dividend_yield": _to_float(dividend_yield_raw),
        "market_cap": market_cap,
        "ipo_date": ipo_date,
        "out_date": out_date,
        "is_st": is_st,
        "source": source,
    }


def _safe_float(v: object) -> float | None:
    """将任意值安全转换为 float；None/NaN/Inf/非数字均返回 None。

    Args:
        v: 待转换的值。

    Returns:
        转换后的浮点数，无法转换时返回 None。
    """
    if v is None:
        return None
    try:
        f = float(str(v))
        if f != f or abs(f) == float("inf"):
            return None
        return f
    except (ValueError, TypeError):
        return None
