"""scripts.a_stock_screen.fivemust.holder — 股东户数数据读取。

优先从 financial_cache 读取已持久化的 holders_change_pct 字段（由
unified_data_pull 盘中/盘后模式写入），缓存缺失时回退到
akshare.stock_zh_a_gdhs 现场拉取，作为条件 4 的补漏数据源。
"""

from __future__ import annotations

from loguru import logger

from scripts._utils import expected_trading_day
from scripts.universe.financial import _safe_float
from trade_krono_cli.cache import get_cache  # noqa: E402


def _ticker_with_prefix(code: str) -> str:
    """将 6 位裸代码转为带交易所前缀的 ticker（sh./sz.）。"""
    if code.startswith("6"):
        return f"sh.{code}"
    return f"sz.{code}"


def _fetch_holder_concentration(
    codes: list[str],
    date_str: str | None = None,
) -> dict[str, float | None]:
    """从 financial_cache 获取股东户数环比变化率，作为条件 4 的补漏数据源。

    优先读取持久化缓存（holders_change_pct），缓存缺失时回退到
    akshare.stock_zh_a_gdhs 现场拉取全量数据。

    股东户数环比减少（<0），说明筹码集中，疑似主力高控盘。

    数据仅用于本次运行的条件 4 补漏，不持久化到本地缓存。

    Args:
        codes: 需要补漏的 6 位裸代码列表。
        date_str: 分析日期（YYYY-MM-DD），缺省使用最近交易日。

    Returns:
        {bare_code: holder_change_pct}，环比变化率（负数表示减少）；
        无数据时值为 None。
    """
    if date_str is None:
        date_str = expected_trading_day()

    # 优先从缓存读取
    cache = get_cache()
    result: dict[str, float | None] = {}
    missing: list[str] = []
    for code in codes:
        ticker = _ticker_with_prefix(code)
        data = cache.get_financial(ticker, date_str)
        if data and data.get("holders_change_pct") is not None:
            try:
                result[code] = float(data["holders_change_pct"])
            except (TypeError, ValueError):
                result[code] = None
                missing.append(code)
        else:
            result[code] = None
            missing.append(code)

    if missing:
        logger.info(
            f"股东户数：缓存命中 {len(codes) - len(missing)}/{len(codes)} 只，"
            f"需 akshare 回退 {len(missing)} 只"
        )
        # 回退到 akshare 全量拉取
        try:
            import akshare as ak  # noqa: PLC0415

            df = ak.stock_zh_a_gdhs()
            if df is not None and not df.empty:
                ak_map: dict[str, float | None] = {}
                for _, r in df.iterrows():
                    code = str(r.get("代码", "")).strip()
                    if not code:
                        continue
                    code = code.zfill(6)
                    curr = _safe_float(r.get("股东户数-本次"))
                    prev = _safe_float(r.get("股东户数-上次"))
                    if curr is not None and prev is not None and prev > 0:
                        ak_map[code] = (curr - prev) / prev
                    else:
                        ak_map[code] = None
                for code in missing:
                    if code in ak_map:
                        result[code] = ak_map[code]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"⚠️ 股东户数接口获取失败（条件 4 接口补漏跳过）: {exc}")

    # 只返回请求的 codes
    return {c: result.get(c) for c in codes}

__all__ = [
    "_fetch_holder_concentration",
]
