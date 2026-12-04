"""TA 缓存操作 — get_ta / set_ta。

支持版本化缓存，包含：
  · version: 数据版本（用于条件更新）
  · trace_id: 请求追踪 ID（用于审计）
  · input_hash: 输入哈希（用于检测参数变化）
  · conditional upsert: 只有当存储版本 <= incoming 版本时才更新
"""

from __future__ import annotations

import json
import time
import uuid
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from sqlite3 import Connection

    from trade_krono_cli.cache.base import Cache

from trade_krono_cli.cache.json_table import JsonCacheTable


class TADataCache(JsonCacheTable):
    """TA 分析结果缓存操作集（版本化）。"""

    _table = "ta_cache"
    _key_cols: tuple[str, ...] = (
        "ticker",
        "date",
        "config_hash",
        "prompt_ver",
        "model_ver",
    )
    _log_name = "TA 缓存"

    def __init__(self, cache: Cache) -> None:
        super().__init__(cache)

    # ── 读：多取 version 列，并向结果注入 _cache_version / _cache_created ─

    def _select_columns(self) -> str:
        return "data, created, ttl, version"

    def _enrich_result(self, result: dict[str, Any], row: tuple) -> dict[str, Any]:
        result["_cache_version"] = row[3]
        result["_cache_created"] = row[1]
        return result

    def get_ta(
        self,
        ticker: str,
        date: str,
        config_hash: str = "",
        prompt_ver: str = "",
        model_ver: str = "",
    ) -> dict[str, Any] | None:
        """从缓存中获取指定股票的 TA 分析结果。"""
        return self.get(  # type: ignore[no-any-return]
            ticker=ticker,
            date=date,
            config_hash=config_hash,
            prompt_ver=prompt_ver,
            model_ver=model_ver,
        )

    # ── 写：版本化条件 upsert ──────────────────────────────────────────

    def set_ta(
        self,
        ticker: str,
        date: str,
        result: dict[str, Any],
        config_hash: str = "",
        prompt_ver: str = "",
        model_ver: str = "",
        ttl: float = 86400,
        input_hash: str = "",
    ) -> None:
        """写入 TA 缓存（条件 upsert）。

        如果已存在相同 key 的记录，只有当 incoming version > stored version
        时才更新，防止旧数据覆盖新数据。
        """
        trace_id = str(uuid.uuid4())[:8]
        incoming_version = int(time.time())

        def _upsert(conn: Connection) -> None:
            existing = conn.execute(
                "SELECT version, input_hash FROM ta_cache "
                "WHERE ticker=? AND date=? AND config_hash=? AND prompt_ver=? AND model_ver=?",
                (
                    ticker,
                    date,
                    config_hash,
                    prompt_ver,
                    model_ver,
                ),
            ).fetchone()

            if existing:
                stored_version, stored_hash = existing
                should_update = incoming_version > stored_version or (
                    bool(input_hash) and input_hash != (stored_hash or "")
                )
                if should_update:
                    conn.execute(
                        "UPDATE ta_cache SET data=?, version=?, trace_id=?, input_hash=?, ttl=?, created=? "
                        "WHERE ticker=? AND date=? AND config_hash=? AND prompt_ver=? AND model_ver=?",
                        (
                            json.dumps(result, ensure_ascii=False).encode(),
                            incoming_version,
                            trace_id,
                            input_hash,
                            ttl,
                            time.time(),
                            ticker,
                            date,
                            config_hash,
                            prompt_ver,
                            model_ver,
                        ),
                    )
                    logger.debug(f"📦 TA 缓存更新: {ticker} v{incoming_version}")
                else:
                    logger.debug(
                        f"📦 TA 缓存跳过: {ticker} 版本不更新 (stored={stored_version}, incoming={incoming_version})"
                    )
            else:
                conn.execute(
                    "INSERT INTO ta_cache "
                    "(ticker, date, config_hash, prompt_ver, model_ver, ttl, data, version, trace_id, input_hash, created) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ticker,
                        date,
                        config_hash,
                        prompt_ver,
                        model_ver,
                        ttl,
                        json.dumps(result, ensure_ascii=False).encode(),
                        incoming_version,
                        trace_id,
                        input_hash,
                        time.time(),
                    ),
                )
                logger.debug(f"📦 TA 缓存写入: {ticker} v{incoming_version} trace={trace_id}")

        self._cache._transaction(_upsert)
