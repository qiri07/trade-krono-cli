"""通用 JSON 缓存表操作 — 统一 ta_cache / kronos_cache / financial_cache 的 get/set/TTL/损坏处理。

ta_cache / kronos_cache / financial_cache 三张表曾各自实现近乎逐字相同的
读写逻辑（查询→TTL 判定→json.loads 损坏容错；json.dumps→upsert→time.time()）。
本模块抽象出 JsonCacheTable 基类，子类仅需声明表名与主键列，即可复用
读写骨架；写入与读取后的字段注入通过钩子方法扩展，保留 TA 的版本化
条件 upsert 等差异行为。
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from loguru import logger

from trade_krono_cli.cache.base import CACHE_TABLES, _validate_table_name

if TYPE_CHECKING:
    from sqlite3 import Connection

    from trade_krono_cli.cache.base import Cache


class JsonCacheTable:
    """单表 JSON 缓存的通用操作集。

    子类需设置类属性：
      - _table: 表名（必须在 CACHE_TABLES 白名单中，构造时会校验）
      - _key_cols: 主键列名元组，顺序与 SQL 参数绑定一致
      - _log_name: 警告日志中的表显示名
    """

    _table: str
    _key_cols: tuple[str, ...]
    _log_name: str

    def __init__(self, cache: Cache) -> None:
        _validate_table_name(self._table, CACHE_TABLES)
        self._cache = cache

    # ── SQL 构造 ──────────────────────────────────────────────────────

    def _key_params(self, **key_parts: str | int) -> tuple[str | int, ...]:
        return tuple(key_parts[col] for col in self._key_cols)

    def _where_clause(self) -> str:
        return " AND ".join(f"{col}=?" for col in self._key_cols)

    def _select_columns(self) -> str:
        """SELECT 子句的列部分，子类可扩展（如 TA 需额外取 version）。"""
        return "data, created, ttl"

    # ── 读：查询 → TTL 判定 → JSON 反序列化 → 损坏容错 → 字段注入 ─────

    def get(self, **key_parts: str | int) -> dict[str, Any] | None:
        """按主键读取缓存；过期或损坏时返回 None。"""
        # 表名/列名均来自类常量并经白名单校验，无外部可控拼接。
        row = self._cache._query_one(  # noqa: S608 — 表名/列名均来自白名单校验后的类常量
            f"SELECT {self._select_columns()} FROM {self._table} WHERE {self._where_clause()}",  # noqa: S608 — 同上
            self._key_params(**key_parts),
        )
        if row is None:
            return None
        data, created, ttl = row[0], row[1], row[2]
        if ttl < 0 or (ttl > 0 and time.time() - created > ttl):
            return None
        try:
            result = json.loads(data)
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning(
                f"⚠️ {self._log_name} 缓存数据损坏，按未命中处理 keys={key_parts}: {exc}"
            )
            return None
        return self._enrich_result(result, row)

    def _enrich_result(self, result: dict[str, Any], row: tuple) -> dict[str, Any]:
        """读取后在结果 dict 上注入额外字段（TA 需注入 _cache_version/_cache_created）。"""
        return result

    # ── 写：json.dumps → upsert → time.time() ─────────────────────────

    def set(self, result: dict[str, Any], ttl: float, **key_parts: str | int) -> None:
        """按主键写入缓存（已存在则覆盖并刷新 created/ttl）。"""
        payload = json.dumps(result, ensure_ascii=False).encode()

        def _upsert(conn: Connection) -> None:
            self._upsert_row(conn, key_parts, payload, ttl)

        self._cache._transaction(_upsert)

    def _upsert_row(
        self,
        conn: Connection,
        key_parts: dict[str, str | int],
        payload: bytes,
        ttl: float,
    ) -> None:
        """默认 upsert：存在则 UPDATE，不存在则 INSERT。子类可覆盖（如 TA 的版本化条件更新）。"""
        params = self._key_params(**key_parts)
        existing = conn.execute(  # noqa: S608 — 表名/列名均来自白名单校验后的类常量
            f"SELECT 1 FROM {self._table} WHERE {self._where_clause()}", params  # noqa: S608 — 同上
        ).fetchone()
        if existing:
            conn.execute(  # noqa: S608 — 同上
                f"UPDATE {self._table} SET data=?, ttl=?, created=? WHERE {self._where_clause()}",  # noqa: S608 — 同上
                (payload, ttl, time.time(), *params),
            )
        else:
            cols = ", ".join(self._key_cols)
            places = ", ".join("?" for _ in self._key_cols)
            conn.execute(  # noqa: S608 — 同上
                f"INSERT INTO {self._table} ({cols}, ttl, data, created) "  # noqa: S608 — 同上
                f"VALUES ({places}, ?, ?, ?)",  # noqa: S608 — 同上
                (*params, ttl, payload, time.time()),
            )
