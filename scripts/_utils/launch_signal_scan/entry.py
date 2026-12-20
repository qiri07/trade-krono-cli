"""scripts._utils.launch_signal_scan.entry — 单只信号 JSON 条目构造与元数据查表。"""

from __future__ import annotations

from scripts._utils.launch_signals import LaunchSignalResult

from .kline import _ticker_to_code6


def _lookup_meta(
    metadata: dict[str, dict[str, object]], ticker: str
) -> dict[str, object]:
    """在元数据索引中查单只票，兼容带前缀与裸代码两种键。"""
    from scripts._utils.metadata import normalize_ticker_key, strip_ticker_prefix

    normalized = normalize_ticker_key(ticker)
    bare = strip_ticker_prefix(normalized)
    for key in (ticker, normalized, bare):
        value = metadata.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _build_launch_signal_entry(
    ticker: str,
    result: LaunchSignalResult,
    metadata: dict[str, dict[str, object]],
    name_map: dict[str, str] | None = None,
) -> dict[str, object]:
    """构造单只信号的 JSON 条目。

    优先从 ``name_map`` 获取股票名称（来自 stock_name_cache，命中不联网），
    缺失时回退到 metadata 中的 name 字段。
    """
    code6 = _ticker_to_code6(ticker)
    name = ""
    # 优先使用独立的名称映射（stock_name_cache，数据更完整）
    if name_map:
        bare = code6
        name = str(name_map.get(bare, "") or "")
    # 回退：从 metadata 中获取
    if not name:
        meta = _lookup_meta(metadata, ticker)
        if isinstance(meta, dict):
            name = str(meta.get("name", "") or "")
    entry: dict[str, object] = {
        "ticker": ticker,
        "code": code6,
        "name": name,
        "signal": result.signal,
        "score": result.score,
        "reasons": result.reasons,
        "kill_switch": result.kill_switch,
        "metrics": result.metrics,
    }
    return entry
