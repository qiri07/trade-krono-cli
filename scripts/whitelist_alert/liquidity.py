from __future__ import annotations

from scripts._utils import load_metadata_index

from .financial import _safe_float


def _check_liquidity_and_market_cap(
    ticker: str,
) -> tuple[float | None, float | None]:
    """从 metadata / hk_metadata 读取近 20 日日均成交额与总市值（亿元）。"""
    metadata = load_metadata_index(include_non_astock=True)
    meta = metadata.get(ticker)
    if not meta:
        bare = ticker.split(".")[-1] if "." in ticker else ticker
        meta = metadata.get(bare, {})
    if not isinstance(meta, dict):
        meta = {}

    avg_amount = _safe_float(meta.get("turnover_20d_avg"))  # 元
    avg_amount_yi = (avg_amount / 100_000_000.0) if avg_amount is not None else None

    market_cap = _safe_float(meta.get("market_cap"))  # 已是亿元
    return avg_amount_yi, market_cap
