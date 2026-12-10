"""同花顺 Provider 响应解析与代码转换工具。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd
import requests
from loguru import logger

from trade_krono_cli.utils import safe_float


def _date_to_ms(date_str: str) -> int:
    """YYYY-MM-DD → 毫秒时间戳（Asia/Shanghai）。"""
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    return int(dt.timestamp() * 1000)


def _ticker_to_thscode(ticker: str) -> str | None:
    """sh.600519 → 600519.SH / sz.000858 → 000858.SZ / bj.920002 → 920002.BJ."""
    parts = ticker.split(".")
    if len(parts) != 2:
        return None
    prefix, code = parts
    if prefix == "sh":
        return f"{code}.SH"
    if prefix == "sz":
        return f"{code}.SZ"
    if prefix == "bj":
        return f"{code}.BJ"
    return None


def _thscode_to_ticker(thscode: str) -> str:
    """600519.SH → sh.600519 / 000858.SZ → sz.000858."""
    if "." not in thscode:
        return ""
    code, exchange = thscode.rsplit(".", 1)
    prefix = exchange.lower()
    return f"{prefix}.{code}"


def parse_kline_data(data: dict[str, Any]) -> tuple[
    list[datetime],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
] | None:
    """解析 K 线响应数据。"""
    items = data.get("item", [])
    if not items:
        return None

    timestamps: list[datetime] = []
    open_list: list[float] = []
    high_list: list[float] = []
    low_list: list[float] = []
    close_list: list[float] = []
    volume_list: list[float] = []
    amount_list: list[float] = []

    for item in items:
        ms = safe_float(item.get("date_ms"))
        if ms is None:
            continue
        timestamps.append(datetime.fromtimestamp(ms / 1000))
        open_list.append(safe_float(item.get("open_price")) or 0.0)
        high_list.append(safe_float(item.get("high_price")) or 0.0)
        low_list.append(safe_float(item.get("low_price")) or 0.0)
        close_list.append(safe_float(item.get("close_price")) or 0.0)
        # volume 单位为股
        volume_list.append(safe_float(item.get("volume")) or 0.0)
        amount_list.append(safe_float(item.get("turnover")) or 0.0)

    return (
        timestamps,
        open_list,
        high_list,
        low_list,
        close_list,
        volume_list,
        amount_list,
    )


def parse_quote_data(data: dict[str, Any], ticker: str) -> dict[str, Any] | None:
    """解析实时行情响应数据。"""
    items = data.get("item", [])
    if not items:
        return None

    item = items[0]
    return {
        "ticker": ticker,
        "price": safe_float(item.get("last_price")),
        "source": "tonghuashun",
    }


def fetch_pe_pb_industry_from_tencent(thscode: str) -> tuple[float | None, float | None, str | None]:
    """从腾讯财经接口获取 PE_TTM / PB / 行业（降级备用）。"""
    pe_ttm: float | None = None
    pb: float | None = None
    industry: str | None = None
    try:
        thscode_part = thscode.split(".")[0]  # "600519.SH" → "600519"
        prefix = "sh" if thscode.endswith(".SH") else "sz"
        tencent_code = f"{prefix}{thscode_part}"
        url = f"https://qt.gtimg.cn/q={tencent_code}"
        resp = requests.get(url, timeout=(5, 10))
        resp.raise_for_status()
        # 格式: v_sh600519="51~贵州茅台~600519~1258.00~...~39~19.32~46~6.26~29~~"
        parts = resp.text.strip().split("~")
        if len(parts) > 46:
            pe_ttm = safe_float(parts[39])  # 市盈率-动态
            pb = safe_float(parts[46])  # 市净率
            industry_raw = parts[29]  # 行业（可能为空）
            industry = industry_raw.strip() if industry_raw else None
    except (requests.RequestException, ValueError, TypeError, AttributeError, IndexError) as e:
        logger.debug(f"腾讯行情解析失败: {str(e)[:120]}")
    return pe_ttm, pb, industry


def fetch_industry_from_akshare(thscode_part: str) -> str | None:
    """从 akshare 获取行业（腾讯不提供行业时的降级）。"""
    try:
        import akshare as ak  # type: ignore

        df = ak.stock_zh_a_spot_em()
        row = df[df["代码"] == thscode_part]
        if not row.empty:
            ind = row.iloc[0].get("行业")
            return str(ind) if pd.notna(ind) else None
    except (ImportError, ValueError, KeyError, TypeError, AttributeError, OSError) as e:
        logger.debug(f"akshare 行业补充失败: {str(e)[:120]}")
    return None


__all__ = [
    "_date_to_ms",
    "_ticker_to_thscode",
    "_thscode_to_ticker",
    "parse_kline_data",
    "parse_quote_data",
    "fetch_pe_pb_industry_from_tencent",
    "fetch_industry_from_akshare",
]
