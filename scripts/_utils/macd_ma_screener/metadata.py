"""scripts._utils.macd_ma_screener.metadata — 本地 metadata.json 读取。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts._utils import normalize_ticker_key

_META_FILE = Path("outputs/cache/metadata.json")


def _load_local_metadata() -> tuple[dict[str, dict[str, object]], dict[str, float]]:
    """读 outputs/cache/metadata.json，返回 (全量 meta, {ticker: pe_ttm})。"""
    if not _META_FILE.exists():
        return {}, {}
    meta = json.loads(_META_FILE.read_text(encoding="utf-8"))
    pe_map: dict[str, float] = {}
    for k, v in meta.items():
        if isinstance(v, dict):
            pe = v.get("pe_ttm")
            if pe is not None:
                pe_map[normalize_ticker_key(k)] = float(pe)
    return meta, pe_map
