"""trade_krono_cli.data_providers.tencent_provider.parsers — 响应解析工具。"""

from __future__ import annotations

import math
import re
import urllib.parse
import urllib.request
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .constants import (
    _TENCENT_USER_AGENT,
)

if TYPE_CHECKING:
    from trade_krono_cli.data_providers.base import RealtimeQuote


def _tencent_http_get(url: str, params: dict[str, str] | None = None) -> str:
    """GET 请求腾讯财经接口并返回响应文本（默认 GBK）。

    Args:
        url: 接口基础 URL（不含 query）。
        params: 可选 query 参数。

    Returns:
        响应文本。

    Raises:
        RuntimeError: 请求失败（网络 / 协议错误）时抛出。
    """
    target = url
    if params:
        target = f"{url}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(  # noqa: S310
        target,
        headers={"User-Agent": _TENCENT_USER_AGENT},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            charset = response.headers.get_content_charset() or "gbk"
            return response.read().decode(charset)
    except Exception as exc:  # noqa: BLE001 — 数据源侧错误统一由调用方降级
        raise RuntimeError(f"tencent 请求 {target} 失败: {type(exc).__name__}") from exc


def _tencent_num(value: Any) -> float | None:
    """把来源字段安全转为 float；空 / 布尔 / 非数字返回 None。

    Args:
        value: 来源字段原始值。

    Returns:
        数值，不可用时返回 None。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).replace(",", "").strip()
        if text in ("", "-", "--"):
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _tencent_req_num(value: Any, what: str) -> float:
    """必填数值（价格 / 成交量等）：不可用时抛 ``RuntimeError``（源格式异常，不归为参数错）。"""
    number = _tencent_num(value)
    if number is None:
        raise RuntimeError(f"tencent 来源字段 {what} 为空或非数字: {value!r}")
    return number


def _tencent_src_date(value: Any) -> str:
    """来源返回的日期 → ``YYYY-MM-DD``。认不出即抛 ``RuntimeError``。"""
    text = str(value).strip()
    fmt = "%Y%m%d" if re.fullmatch(r"[0-9]{8}", text) else "%Y-%m-%d"
    try:
        return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
    except ValueError as exc:
        raise RuntimeError(f"tencent 来源返回无法识别的日期: {value!r}") from exc


def _iter_quote_blocks(data: str) -> list[tuple[str, list[str]]]:
    """把腾讯行情响应拆成 ``[(代码, 字段列表), ...]``。

    Args:
        data: ``_tencent_http_get`` 返回的原始文本（形如 ``v_sh600519="1~..."``）。

    Returns:
        ``(腾讯代码, '~' 分隔的字段列表)`` 列表；格式异常的行直接跳过。
    """
    blocks: list[tuple[str, list[str]]] = []
    for line in data.strip().split(";"):
        stripped = line.strip().rstrip(";").strip()
        if not stripped or "=" not in stripped or '"' not in stripped:
            continue
        key = stripped.split("=", 1)[0].split("_")[-1].strip().lower()
        parts = stripped.split('"')
        if len(parts) < 2 or not key:
            continue
        blocks.append((key, parts[1].split("~")))
    return blocks


def _quote_from_values(vals: list[str], ticker: str) -> RealtimeQuote | None:
    """把腾讯行情字段列表转成 :class:`RealtimeQuote`。

    Args:
        vals: ``~`` 分隔的腾讯行情字段（不短于 53 项）。
        ticker: 归一化 ticker（用于回填 ``RealtimeQuote.ticker``）。

    Returns:
        字段不足（停牌/退市/格式变化）时返回 None。
    """
    # RealtimeQuote 从 base 导入，避免循环依赖
    from trade_krono_cli.data_providers.base import RealtimeQuote  # noqa: PLC0415

    if len(vals) < 53:
        return None
    return RealtimeQuote(
        ticker=ticker,
        name=vals[1].strip(),
        price=_tencent_num(vals[3]),
        pe=_tencent_num(vals[39]),
        pb=_tencent_num(vals[46]),
        market_cap=_tencent_num(vals[45]),
        turnover=_tencent_num(vals[38]),
        source="tencent",
    )


# 模块级冷却状态（供类方法 _tencent_kline_call 使用）
_host_down_until: dict[str, float] = {}

__all__ = [
    "_tencent_http_get",
    "_tencent_num",
    "_tencent_req_num",
    "_tencent_src_date",
    "_iter_quote_blocks",
    "_quote_from_values",
    "_host_down_until",
]
