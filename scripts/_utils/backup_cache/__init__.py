"""scripts._utils.backup_cache — 核心数据备份（包）。

将原 scripts/backup_cache.py 的纯逻辑拆分为焦点子模块：
  constants   — DEFAULT_KEEP / TIMESTAMP_FMT / _BACKUP_NAME_RE / _FAMILIES
  fingerprint — _sqlite_header / _source_fingerprint / _fingerprint_matches
  state       — _load_state / _save_state
  listing     — list_backups / _latest_backup
  snapshot    — _should_skip / _next_backup_path
  sqlite_backup — _verify_sqlite / _backup_sqlite / _backup_differential
  json_backup   — BackupError / _backup_json
  core        — backup_file / prune_backup

CLI 入口与编排（get_cache_dir / backup_all / check_status / main）保留在
scripts/backup_cache.py，以保持 `uv run python scripts/backup_cache.py`
的调用方式，以及测试对 `scripts.backup_cache.*` 的 monkeypatch 契约不变。
"""

from __future__ import annotations

from .constants import (  # noqa: F401,E402
    _BACKUP_NAME_RE,
    _FAMILIES,
    DEFAULT_KEEP,
    TIMESTAMP_FMT,
)
from .core import backup_file, prune_backups  # noqa: F401,E402
from .fingerprint import (  # noqa: F401,E402
    _fingerprint_matches,
    _source_fingerprint,
    _sqlite_header,
)
from .json_backup import BackupError, _backup_json  # noqa: F401,E402
from .listing import _latest_backup, list_backups  # noqa: F401,E402
from .snapshot import _next_backup_path, _should_skip  # noqa: F401,E402
from .sqlite_backup import (  # noqa: F401,E402
    _backup_differential,
    _backup_sqlite,
    _verify_sqlite,
)
from .state import _load_state, _save_state  # noqa: F401,E402

__all__ = [
    "BackupError",
    "DEFAULT_KEEP",
    "TIMESTAMP_FMT",
    "_BACKUP_NAME_RE",
    "_FAMILIES",
    "_backup_differential",
    "_backup_json",
    "_backup_sqlite",
    "_fingerprint_matches",
    "_latest_backup",
    "_load_state",
    "_next_backup_path",
    "_save_state",
    "_should_skip",
    "_sqlite_header",
    "_source_fingerprint",
    "_verify_sqlite",
    "backup_file",
    "list_backups",
    "prune_backups",
]
