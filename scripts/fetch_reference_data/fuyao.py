"""同花顺 Fuyao API 客户端与股息率计算（从 fetch_reference_data.py 拆分）。

包含 _get_fuyao_api_key、_fuyao_api_get、_fuyao_first_number、
_calc_dividend_yield_for_ticker、_calc_dividend_yields_batch、
_calc_dividend_yields_for_tickers。
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from loguru import logger

from trade_krono_cli.data_providers.rate_limiter import get_rate_limiter

from .models import _FUYAO_BASE, _safe_float, _StockMetadata


def _get_fuyao_api_key() -> str:
    """动态读取 Fuyao API Key（调用时读取，避免模块 import 时 .env 尚未加载）。

    优先读 HITHINK_FINANCE_API_KEY，兼容 FUYAO_API_KEY。

    Returns:
        非空的 API Key 字符串；未配置时返回空字符串。
    """
    return (
        os.getenv("HITHINK_FINANCE_API_KEY", "").strip()
        or os.getenv("FUYAO_API_KEY", "").strip()
    )


def _fuyao_api_get(
    path: str, params: dict[str, str] | None = None, timeout: int = 8
) -> dict | None:
    """通过 urllib 向同花顺 Fuyao API 发 GET 请求并返回解析后的 JSON。

    不使用 curl 子进程，避免额外进程开销；所有请求均携带 X-api-key 认证头。
    每次调用前通过 RateLimiter 限流（provider="fuyao"），避免多 worker 并发
    时 HTTP 实际频率超过配置值（默认 2 请求/秒）。

    Args:
        path: API 路径，如 ``/api/a-share/financials/cash-flow-statements``。
        params: 查询参数，如 ``{"thscode": "600519.SH", "period": "annual", "limit": "1"}``。
        timeout: 请求超时秒数。

    Returns:
        解析后的 JSON dict；未配置 API Key、请求失败或非 200 响应时返回 None。
    """
    api_key = _get_fuyao_api_key()
    if not api_key:
        return None
    # 每次 HTTP 请求前限流，保证实际频率不超过 RateLimiter 配置值
    limiter = get_rate_limiter()
    wait = limiter.acquire(provider="fuyao")
    if wait > 0:
        time.sleep(wait)
    url = _FUYAO_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(  # noqa: S310 - 仅访问配置中的可信 HTTP API
        url,
        headers={
            "X-api-key": api_key,
            "User-Agent": "trade-krono-cli/1.0",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL 来源受控
            body = resp.read().decode("utf-8")
        data: object = json.loads(body)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:
        return None


def _fuyao_first_number(
    path: str, params: dict[str, str] | None, field: str
) -> float | None:
    """通过 Fuyao API 获取单数值字段。

    调用指定接口，取返回 ``data.item[0]`` 中的字段并安全转为 float；
    接口失败、code 非 0、字段缺失或数值非正数均返回 None。

    Args:
        path: API 路径，如 ``/api/a-share/financials/cash-flow-statements``。
        params: 查询参数。
        field: 要提取的字段名，如 ``pay_dividends_profits_interest_cash``。

    Returns:
        字段的 float 值，获取失败或非正数时返回 None。
    """
    data = _fuyao_api_get(path, params)
    if data is None or data.get("code") != 0:
        return None
    items = data.get("data", {}).get("item", [])
    if not isinstance(items, list) or not items:
        return None
    value = _safe_float(items[0].get(field))
    if value is None or value <= 0:
        return None
    return value


def _calc_dividend_yield_for_ticker(ticker: str) -> float | None:
    """计算单只 A 股的股息率（%）。

    公式：股息率 = 分红总额 / (PE_TTM × 净利润) × 100%
    其中 分红总额 来自现金流量表，净利润 来自利润表，PE_TTM 来自估值快照。
    三接口均需成功返回且数值大于 0，否则返回 None。

    Args:
        ticker: 带交易所前缀的 A 股 ticker，如 ``sh.600519``。

    Returns:
        股息率百分比（%），无法计算时返回 None。
    """
    thscode = ticker_to_thscode(ticker)
    if not thscode or "." not in ticker:
        return None

    pay_div = _fuyao_first_number(
        "/api/a-share/financials/cash-flow-statements",
        {"thscode": thscode, "period": "annual", "limit": "1"},
        "pay_dividends_profits_interest_cash",
    )
    net_profit = _fuyao_first_number(
        "/api/a-share/financials/income-statements",
        {"thscode": thscode, "period": "annual", "limit": "1"},
        "parent_holder_net_profit",
    )
    pe_ttm = _fuyao_first_number(
        "/api/a-share/valuations/snapshot",
        {"thscodes": thscode},
        "pe_ttm",
    )
    if pay_div is None or net_profit is None or pe_ttm is None:
        return None

    # 股息率 = 分红总额 / (PE_TTM × 净利润) × 100%
    # 推导：股价 × 总股本 = PE_TTM × EPS × (净利润 / EPS) = PE_TTM × 净利润
    # 注意：净利润取最近一个完整年报，PE_TTM 为滚动 12 个月，
    # 年报未披露期（如 1–4 月）两者存在最多约一个季度的口径偏差。
    return (pay_div / (pe_ttm * net_profit)) * 100


def _calc_dividend_yields_batch(
    results: dict[str, _StockMetadata | None],
    tickers: list[str],
) -> None:
    """批量计算并填充缺失股息率的 A 股元数据。

    仅对 ``dividend_yield is None`` 的 ticker 调用 Fuyao API 补计算；
    未配置 API Key 时直接 warning 返回，不做任何网络请求。
    使用 ThreadPoolExecutor 并发拉取（2 worker），每次 HTTP 请求在
    ``_fuyao_api_get`` 内部通过 RateLimiter 限流（每秒 2 请求），
    避免多 worker 并发时实际频率超过配置值。

    Args:
        results: {归一化 ticker: metadata dict 或 None}，原位更新 ``dividend_yield`` 字段。
        tickers: 需要尝试计算股息率的 ticker 列表（已过滤 bj./hk./ETF）。
    """
    if not _get_fuyao_api_key():
        logger.warning("⚠️  未配置 HITHINK_FINANCE_API_KEY/FUYAO_API_KEY，跳过 A 股股息率补计算")
        return

    # 只对 dividend_yield 为 None 的 ticker 计算
    missing: list[str] = []
    for t in tickers:
        m = results.get(t)
        if m is not None and isinstance(m, dict) and m.get("dividend_yield") is None:
            missing.append(t)
    if not missing:
        logger.debug("✅ 所有 ticker 的股息率均已填充，无需补计算")
        return

    logger.info(f"📊 开始 A 股股息率补计算，共 {len(missing)} 只待计算（Fuyao API）")

    success = 0
    failed = 0

    def _calc_one(ticker: str) -> tuple[str, float | None]:
        try:
            dy = _calc_dividend_yield_for_ticker(ticker)
            return (ticker, dy)
        except Exception as e:
            logger.debug(f"⚠️  {ticker} 股息率计算异常: {e}")
            return (ticker, None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(_calc_one, t): t for t in missing}
        for i, fut in enumerate(as_completed(futures), 1):
            ticker, dy = fut.result()
            m = results.get(ticker)
            if isinstance(m, dict):
                if dy is not None:
                    m["dividend_yield"] = dy
                    m["dividend_yield_source"] = "fuyao"  # 标记来源，便于审计口径偏差
                    success += 1
                else:
                    failed += 1
            if i % 50 == 0 or i == len(missing):
                logger.info(
                    f"📈 股息率补计算进度: {i}/{len(missing)}（成功 {success}，失败 {failed}）"
                )

    logger.info(f"✅ A 股股息率补计算完成: 成功 {success}，失败 {failed}，共 {len(missing)} 只")


def _calc_dividend_yields_for_tickers(
    results: dict[str, _StockMetadata | None], tickers: list[str]
) -> None:
    """批量计算并填充缺失股息率的 A 股元数据。

    仅对 ``dividend_yield is None`` 的 ticker 调用 Fuyao API 补计算；
    未配置 API Key 时直接 warning 返回，不做任何网络请求。

    Args:
        results: {归一化 ticker: 元数据 dict 或 None}，原位更新 ``dividend_yield`` 字段。
        tickers: 需要尝试计算股息率的 ticker 列表（已过滤 bj./hk./ETF）。
    """
    dividend_yield_missing: list[str] = []
    for t in tickers:
        if t.startswith("hk."):
            continue
        meta_val: _StockMetadata | None = results.get(t)
        if (
            meta_val is not None
            and isinstance(meta_val, dict)
            and meta_val.get("dividend_yield") is None
        ):
            dividend_yield_missing.append(t)
    _calc_dividend_yields_batch(results, dividend_yield_missing)


# ticker_to_thscode is used in _calc_dividend_yield_for_ticker; import at runtime to avoid circular import
from scripts._utils import ticker_to_thscode  # noqa: E402
