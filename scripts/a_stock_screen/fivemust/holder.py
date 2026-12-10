"""scripts.a_stock_screen.fivemust.holder — akshare 股东户数接口补漏。"""

from __future__ import annotations

from loguru import logger

from .financial import _safe_float


def _fetch_holder_concentration(
    codes: list[str],
) -> dict[str, float | None]:
    """从 akshare 接口获取股东户数环比，作为条件4的补漏数据源。

    全量获取一次 akshare.stock_zh_a_gdhs()，提取股东户数本次/上次，
    计算环比变化率。股东户数环比减少（<0），说明筹码集中，疑似主力高控盘。

    数据仅用于本次运行的条件4补漏，不持久化到本地缓存（若需持久化，
    可写入 buffett_cache.db 的新表 cache_holder）。

    Args:
        codes: 需要补漏的 6 位裸代码列表。

    Returns:
        {bare_code: holder_change_pct}，环比变化率（负数表示减少）；
        无数据时值为 None。
    """
    try:
        import akshare as ak  # noqa: PLC0415

        df = ak.stock_zh_a_gdhs()
        if df is None or df.empty:
            return {}
        result: dict[str, float | None] = {}
        for _, r in df.iterrows():
            code = str(r.get("代码", "")).strip()
            curr = _safe_float(r.get("股东户数-本次"))
            prev = _safe_float(r.get("股东户数-上次"))
            if code and curr is not None and prev is not None and prev > 0:
                result[code] = (curr - prev) / prev
        # 只返回请求的 codes
        return {c: result.get(c) for c in codes}
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"⚠️ 股东户数接口获取失败（条件4接口补漏跳过）: {exc}")
        return {}
