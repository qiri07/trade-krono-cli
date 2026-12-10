"""参考数据元数据拉取包（从 fetch_reference_data.py 拆分）。

子模块：
  - models:      _StockMetadata TypedDict, _normalize_ticker_row, _safe_float,
                 FETCH_PER_TICKER_TIMEOUT, _FUYAO_BASE
  - akshare_source: _collect_metadata, _fetch_akshare_all_metadata,
                    _enrich_metadata_serial, _fetch_metadata_urllib,
                    _get_metadata_file
  - fuyao:       _get_fuyao_api_key, _fuyao_api_get, _fuyao_first_number,
                 _calc_dividend_yield_for_ticker, _calc_dividend_yields_batch,
                 _calc_dividend_yields_for_tickers
  - persistence: METADATA_FILE, CHECKPOINT_FILE, _load_existing_metadata,
                 load_checkpoint, save_checkpoint, clear_checkpoint,
                 _atomic_write_json, metadata_age_hours,
                 refresh_metadata_if_stale, _persist_metadata
  - cli:         main, _query_name_baostock, _seed_name_cache,
                 _filter_tickers, _build_results, _log_collection_result,
                 _backfill_missing_names, FETCH_PER_TICKER_TIMEOUT
"""

from __future__ import annotations

from .akshare_source import (
    _collect_metadata,
    _enrich_metadata_serial,
    _fetch_akshare_all_metadata,
    _fetch_metadata_urllib,
    _get_metadata_file,  # noqa: F401 - 向后兼容重导出
)
from .cli import (
    FETCH_PER_TICKER_TIMEOUT,  # noqa: F401 - 裸名导出：shim 与测试 patch 需要
    _backfill_missing_names,
    _build_results,
    _filter_tickers,
    _log_collection_result,
    _query_name_baostock,
    _seed_name_cache,
    main,
)
from .fuyao import (
    _calc_dividend_yield_for_ticker,
    _calc_dividend_yields_batch,
    _calc_dividend_yields_for_tickers,
    _fuyao_api_get,
    _fuyao_first_number,
    _get_fuyao_api_key,
    _safe_float,
)
from .models import (
    _FUYAO_BASE,  # noqa: F401
    _normalize_ticker_row,
    _StockMetadata,
)
from .models import (
    FETCH_PER_TICKER_TIMEOUT as _MODELS_FETCH_PER_TICKER_TIMEOUT,  # noqa: F401
)
from .models import (
    _safe_float as _models_safe_float,  # noqa: F401
)
from .persistence import (
    CHECKPOINT_FILE,
    METADATA_FILE,
    _atomic_write_json,
    _load_existing_metadata,
    _persist_metadata,
    clear_checkpoint,
    load_checkpoint,
    metadata_age_hours,
    refresh_metadata_if_stale,
    save_checkpoint,
)
from .persistence import (
    _get_metadata_file as _persistence_get_metadata_file,  # noqa: F401
)

# 向后兼容：在 shim 模块命名空间中暴露所有公共名称，供 tests monkeypatch
__all__ = [
    "METADATA_FILE",
    "CHECKPOINT_FILE",
    "_StockMetadata",
    "_normalize_ticker_row",
    "_safe_float",
    "_fetch_akshare_all_metadata",
    "_enrich_metadata_serial",
    "_fetch_metadata_urllib",
    "_collect_metadata",
    "_get_fuyao_api_key",
    "_fuyao_api_get",
    "_fuyao_first_number",
    "_calc_dividend_yield_for_ticker",
    "_calc_dividend_yields_batch",
    "_calc_dividend_yields_for_tickers",
    "_load_existing_metadata",
    "load_checkpoint",
    "save_checkpoint",
    "clear_checkpoint",
    "_atomic_write_json",
    "metadata_age_hours",
    "refresh_metadata_if_stale",
    "_persist_metadata",
    "_query_name_baostock",
    "_collect_metadata",
    "_seed_name_cache",
    "_filter_tickers",
    "_build_results",
    "_log_collection_result",
    "_backfill_missing_names",
    "main",
    "FETCH_PER_TICKER_TIMEOUT",
]
