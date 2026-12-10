from __future__ import annotations

import requests
from loguru import logger

from .constants import _FUYAO_BASE, _FUYAO_HEADERS
from .financial import _safe_float


def _check_cash_flow(thscode: str) -> float | None:
    """通过同花顺 fuyao 实时接口获取最新一期经营现金流净额（亿元）。

    返回值单位：亿元。接口异常或无 API Key 时返回 None。
    """
    if not _FUYAO_HEADERS["X-api-key"]:
        return None
    try:
        resp = requests.get(
            f"{_FUYAO_BASE}/api/a-share/financials/cash-flow-statements",
            params={"thscode": thscode, "period": "annual", "limit": 1},  # type: ignore[arg-type]
            headers=_FUYAO_HEADERS,
            timeout=15,
        )
        data = resp.json()
        if data.get("code") != 0:
            return None
        items = data.get("data", {}).get("item", [])
        if not items:
            return None
        val = _safe_float(items[0].get("act_cash_flow_net"))
        if val is None:
            return None
        # act_cash_flow_net 单位为元，换算为亿元
        return val / 100_000_000.0
    except Exception as e:  # noqa: BLE001
        logger.debug(f"{thscode} 现金流查询失败: {e}")
        return None
