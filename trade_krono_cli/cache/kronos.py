"""Kronos 缓存操作 — get_kronos / set_kronos。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trade_krono_cli.cache.base import Cache

from trade_krono_cli.cache.json_table import JsonCacheTable


class KronosCache(JsonCacheTable):
    """Kronos 预测结果缓存操作集。"""

    _table = "kronos_cache"
    _key_cols: tuple[str, ...] = (
        "ticker",
        "date",
        "pred_len",
        "sample_cnt",
        "config_hash",
        "model_ver",
    )
    _log_name = "Kronos 缓存"

    def __init__(self, cache: Cache) -> None:
        super().__init__(cache)

    def get_kronos(
        self,
        ticker: str,
        date: str,
        pred_len: int,
        sample_count: int = 1,
        config_hash: str = "",
        model_ver: str = "",
    ) -> dict[str, Any] | None:
        """从缓存中获取指定股票的 Kronos 预测结果。"""
        return self.get(  # type: ignore[no-any-return]
            ticker=ticker,
            date=date,
            pred_len=pred_len,
            sample_cnt=sample_count,
            config_hash=config_hash,
            model_ver=model_ver,
        )

    def set_kronos(
        self,
        ticker: str,
        date: str,
        pred_len: int,
        result: dict[str, Any],
        ttl: float = 86400,
        sample_count: int = 1,
        config_hash: str = "",
        model_ver: str = "",
    ) -> None:
        """将 Kronos 预测结果写入缓存。"""
        self.set(  # type: ignore[no-any-return]
            result,
            ttl,
            ticker=ticker,
            date=date,
            pred_len=pred_len,
            sample_cnt=sample_count,
            config_hash=config_hash,
            model_ver=model_ver,
        )
