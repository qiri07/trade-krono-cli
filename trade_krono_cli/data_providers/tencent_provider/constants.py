"""trade_krono_cli.data_providers.tencent_provider.constants — 常量定义。"""

from __future__ import annotations

_TENCENT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
_TENCENT_KLINE_HOSTS: tuple[str, ...] = (
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
)
_TENCENT_HOST_COOLDOWN_SEC = 120.0
_TENTINEL_MINUTES: frozenset[str] = frozenset({"m1", "m5", "m15", "m30", "m60"})
_TENTINEL_SPAN_DAYS: dict[str, int] = {"day": 700, "week": 3650, "month": 18250}
_SH_INDEX: frozenset[str] = frozenset({"000300", "000905", "000016", "000688", "000852", "000010"})
_QUOTE_BATCH_SIZE: int = 60
_QUOTE_BATCH_INTERVAL_SEC: float = 0.2
_PERIOD_MAP: dict[str, str] = {
    "d": "day",
    "day": "day",
    "w": "week",
    "week": "week",
    "m": "month",
    "month": "month",
    "1min": "m1",
    "2min": "m2",
    "3min": "m3",
    "5min": "m5",
    "15min": "m15",
    "30min": "m30",
    "60min": "m60",
}

__all__ = [
    "_TENCENT_USER_AGENT",
    "_TENCENT_KLINE_HOSTS",
    "_TENCENT_HOST_COOLDOWN_SEC",
    "_TENTINEL_MINUTES",
    "_TENTINEL_SPAN_DAYS",
    "_SH_INDEX",
    "_QUOTE_BATCH_SIZE",
    "_QUOTE_BATCH_INTERVAL_SEC",
    "_PERIOD_MAP",
]
