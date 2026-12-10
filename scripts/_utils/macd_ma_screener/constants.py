"""scripts._utils.macd_ma_screener.constants — MACD+均线筛选常量与路径。"""

from __future__ import annotations

from pathlib import Path

_RESULTS = Path("outputs/results")
_META_FILE = Path("outputs/cache/metadata.json")

# baostock 总股本缓存表（ticker + 季度 → 总股本万股）
_SHARE_CAP_TABLE = "share_cap_cache"
