#!/usr/bin/env python3
"""批量拉取股票元数据（参考数据）。

此文件为向后兼容的 shim，实际逻辑已拆分至 scripts/fetch_reference_data/ 包：
  models.py      _StockMetadata, _normalize_ticker_row, _safe_float,
                 FETCH_PER_TICKER_TIMEOUT, _FUYAO_BASE
  akshare_source _collect_metadata, _fetch_akshare_all_metadata,
                 _enrich_metadata_serial, _fetch_metadata_urllib
  fuyao          _get_fuyao_api_key, _fuyao_api_get, _fuyao_first_number,
                 _calc_dividend_yield_for_ticker, _calc_dividend_yields_batch,
                 _calc_dividend_yields_for_tickers
  persistence    METADATA_FILE, CHECKPOINT_FILE, _load_existing_metadata,
                 load_checkpoint, save_checkpoint, clear_checkpoint,
                 _atomic_write_json, metadata_age_hours,
                 refresh_metadata_if_stale, _persist_metadata
  cli            main, _query_name_baostock, _seed_name_cache,
                 _filter_tickers, _build_results, _log_collection_result,
                 _backfill_missing_names

用法：
  uv run python scripts/fetch_reference_data.py
  uv run python scripts/fetch_reference_data.py --tickers "000001,002027"
  uv run python scripts/fetch_reference_data.py --force-refresh
  uv run python scripts/fetch_reference_data.py --force-refresh --resume
  uv run python scripts/fetch_reference_data.py --reset-checkpoint
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 向后兼容：所有名称从包中重导出，供外部导入与测试 monkeypatch 使用
from scripts.fetch_reference_data import (  # noqa: E402, F401
    CHECKPOINT_FILE,
    FETCH_PER_TICKER_TIMEOUT,
    METADATA_FILE,
    _calc_dividend_yield_for_ticker,
    _calc_dividend_yields_batch,
    _calc_dividend_yields_for_tickers,
    _collect_metadata,
    _enrich_metadata_serial,
    _fetch_akshare_all_metadata,
    _fetch_metadata_urllib,
    _filter_tickers,
    _fuyao_api_get,
    _fuyao_first_number,
    _get_fuyao_api_key,
    _log_collection_result,
    _normalize_ticker_row,
    _persist_metadata,
    _query_name_baostock,
    _safe_float,
    _seed_name_cache,
    _StockMetadata,
    clear_checkpoint,
    load_checkpoint,
    main,
    metadata_age_hours,
    refresh_metadata_if_stale,
    save_checkpoint,
)
