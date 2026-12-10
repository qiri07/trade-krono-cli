from __future__ import annotations

from scripts._utils import ST_NAME_KEYWORDS_MINIMAL, is_st_name

from .ticker import _get_name


def _is_st(ticker: str, metadata: dict[str, dict[str, object]]) -> bool:
    """判断是否为 ST / *ST / 退市股票。

    优先读元数据 is_st 标记，缺失时按名称关键词匹配。
    """
    meta = metadata.get(ticker)
    if not meta:
        bare = ticker.split(".")[-1] if "." in ticker else ticker
        meta = metadata.get(bare, {})
    if not isinstance(meta, dict):
        meta = {}
    if bool(meta.get("is_st")):
        return True
    name = meta.get("name") or _get_name(ticker)
    return isinstance(name, str) and is_st_name(name, ST_NAME_KEYWORDS_MINIMAL)
