#!/usr/bin/env python3
"""统一数据拉取：将 metadata.json 与 financial_cache 的盘中/盘后字段合并拉取。

职责：
- 盘中模式（--mode intraday）：拉取 metadata.json 盘中字段（name/industry/ipo_date/out_date/is_st）
  与 financial_cache 财报段（debt_to_asset/roe_median_5y_10y/net_profit_3y_all_positive/
  operating_cashflow_3y_sum_positive/dividend_3y_consecutive/roe_single_period/
  operating_cashflow_single/industry/report_period/holders_*），两者在一次遍历中完成，避免重复拉取。
- 盘后模式（--mode post_market）：拉取 metadata.json 盘后字段（pe_ttm/pb/dividend_yield/
  market_cap/dividend_yield_source）与 financial_cache 估值段（pe_ttm/pb/pcf_ttm/ps_ttm/
  pe_percentile_5y/pb_percentile_5y/holders_*），两者在一次遍历中完成。
- 全量模式（--mode full）：先执行盘中，再执行盘后。

核心机制：
- 断点续传：--resume 读取 data_pull_state_YYYYMMDD_<mode>.json，跳过已完成 ticker。
- 超时重试：akshare 网络调用通过 retry_on_failure 装饰器做指数退避重试。
- 备份：每处理 BATCH_BACKUP 只股票后调用 backup_all 做差异备份。
- 进度持久化：每处理 BATCH_STATE 只股票后写入进度文件，支持中断后续传。

用法：
  uv run python scripts/unified_data_pull.py --mode intraday          # 盘中：财报段 + 元数据盘中字段
  uv run python scripts/unified_data_pull.py --mode post_market      # 盘后：估值段 + 元数据盘后字段
  uv run python scripts/unified_data_pull.py --mode full             # 全量：盘中 + 盘后
  uv run python scripts/unified_data_pull.py --mode intraday --workers 8 --limit 100
  uv run python scripts/unified_data_pull.py --mode post_market --workers 2 --resume
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import expected_trading_day, load_metadata_index
from scripts._utils.data_pull_retry import retry_on_failure
from scripts._utils.data_pull_state import (
    get_pending,
    load_state,
    mark_completed,
    mark_failed,
    save_state,
    state_path,
)
from scripts.backup_cache import backup_all  # noqa: E402
from scripts.fetch_reference_data.persistence import (
    METADATA_FILE,
    _atomic_write_json,
    _load_existing_metadata,
)
from scripts.universe.financial import (
    _fetch_one_financial,
)
from trade_krono_cli.cache import get_cache  # noqa: E402

# ════════════════════════════════════════════════════════════════════════════════
# 常量
# ════════════════════════════════════════════════════════════════════════════════

# 每处理 N 只股票做一次差异备份（备份成本较低，可频繁执行）
BATCH_BACKUP = 500
# 每处理 N 只股票持久化一次进度状态（保证中断后可续传）
BATCH_STATE = 200

# metadata.json 盘中字段（与价格无关）：name / industry / ipo_date / out_date / is_st
_META_INTRADAY_FIELDS: tuple[str, ...] = (
    "name",
    "industry",
    "ipo_date",
    "out_date",
    "is_st",
    "source",
)

# metadata.json 盘后字段（依赖收盘价）：pe_ttm / pb / dividend_yield / market_cap / dividend_yield_source
_META_POSTMARKET_FIELDS: tuple[str, ...] = (
    "pe_ttm",
    "pb",
    "dividend_yield",
    "market_cap",
    "dividend_yield_source",
)

# akshare 网络调用重试策略：3 次，初始 2s，上限 30s
_RETRY = retry_on_failure(max_attempts=3, base_delay=2.0, max_delay=30.0)


def _load_tickers() -> list[str]:
    """从 metadata.json 读取 A 股 ticker 列表（沪深带前缀，去重排序）。

    关闭裸代码键（include_bare_keys=False），避免每只股票因
    ``sh.600519`` 与 ``600519`` 两个 key 被重复拉取。
    """
    meta = load_metadata_index(include_non_astock=False, include_bare_keys=False)
    return sorted(meta.keys())


@_RETRY
def _fetch_meta_intraday(ticker: str) -> dict[str, Any]:
    """拉取单只股票的 metadata 盘中字段（name / industry / ipo_date / out_date / is_st）。

    使用 akshare stock_individual_info_em 串行获取，与 financial 财报段共享同一次遍历。
    被 retry_on_failure 装饰，遇到网络异常自动指数退避重试。
    """
    import akshare as ak  # noqa: PLC0415 - 函数内延迟导入

    code = ticker.split(".", 1)[-1]
    try:
        df = ak.stock_individual_info_em(symbol=code)
        if df is None or df.empty:
            return {}
        info = dict(zip(df["item"], df["value"], strict=True))
        name = str(info.get("股票简称", "") or "").strip() or None
        industry = str(info.get("行业", "")).strip() or None
        ipo_date = str(info.get("上市时间", "")).strip() or None
        out_date = str(info.get("退市时间", "")).strip() or None
        is_st = bool(name and any(kw in name for kw in ("ST", "*ST", "退市")))
        return {
            "name": name,
            "industry": industry,
            "ipo_date": ipo_date,
            "out_date": out_date,
            "is_st": is_st,
            "source": "akshare",
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} metadata 盘中字段获取失败: {exc}")
        return {}


def _fetch_postmarket_snapshot() -> pd.DataFrame | None:
    """拉取全市场实时行情快照（akshare stock_zh_a_spot_em，无参数），供盘后字段复用。

    返回 None 时，调用方自行放弃该股票的盘后元数据拉取，不阻断财务估值段。
    """
    import akshare as ak  # noqa: PLC0415 - 函数内延迟导入

    try:
        df = ak.stock_zh_a_spot_em()
        if df is None or df.empty:
            return None
        return df
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"盘后行情快照获取失败: {exc}")
        return None


@_RETRY
def _fetch_meta_postmarket(
    ticker: str,
    snapshot: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """拉取单只股票的 metadata 盘后字段（pe_ttm / pb / dividend_yield / market_cap）。

    基于全市场快照按代码在本地过滤，避免逐只重复拉取 stock_zh_a_spot_em。
    snapshot 为 None 时自行拉取一次快照。
    被 retry_on_failure 装饰，遇到网络异常自动指数退避重试。
    """
    import akshare as ak  # noqa: PLC0415 - 函数内延迟导入

    code = ticker.split(".", 1)[-1]
    try:
        if snapshot is None:
            snapshot = ak.stock_zh_a_spot_em()
        if snapshot is None or snapshot.empty:
            return {}
        match = snapshot[snapshot["代码"].astype(str) == code]
        if match.empty:
            return {}
        row = match.iloc[0]
        pe_ttm = _safe_float(row.get("市盈率-动态"))
        pb = _safe_float(row.get("市净率"))
        dividend_yield = _safe_float(row.get("股息率") or row.get("股息率TTM"))
        market_cap_raw = row.get("总市值")
        market_cap = (
            float(market_cap_raw)
            if market_cap_raw not in (None, "", "-", "None")
            else None
        )
        return {
            "pe_ttm": pe_ttm,
            "pb": pb,
            "dividend_yield": dividend_yield,
            "market_cap": market_cap,
            "dividend_yield_source": "akshare" if dividend_yield is not None else None,
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} metadata 盘后字段获取失败: {exc}")
        return {}


def _safe_float(v: object) -> float | None:
    """安全转为 float，失败返回 None。"""
    if v is None:
        return None
    try:
        f = float(str(v))
        if f != f or abs(f) == float("inf"):
            return None
        return f
    except (ValueError, TypeError):
        return None


def _merge_metadata_intraday(
    existing: dict[str, dict | None],
    ticker: str,
    fields: dict[str, object],
) -> None:
    """将盘中字段合并进现有 metadata 条目（不覆盖已有非空值）。"""
    entry = existing.get(ticker)
    if not isinstance(entry, dict):
        entry = {}
        existing[ticker] = entry
    for k in _META_INTRADAY_FIELDS:
        v = fields.get(k)
        if v is not None:
            entry[k] = v
    if "source" not in entry or not entry.get("source"):
        entry["source"] = "akshare"


def _merge_metadata_postmarket(
    existing: dict[str, dict | None],
    ticker: str,
    fields: dict[str, object],
) -> None:
    """将盘后字段合并进现有 metadata 条目（覆盖，因为价格随日变动）。"""
    entry = existing.get(ticker)
    if not isinstance(entry, dict):
        entry = {}
        existing[ticker] = entry
    for k in _META_POSTMARKET_FIELDS:
        v = fields.get(k)
        if v is not None:
            entry[k] = v


def _persist_metadata_all(results: dict[str, dict | None]) -> None:
    """原子写入 metadata.json，保留不在本次结果中的旧 key。"""
    stale = [k for k in _load_existing_metadata() if k not in results]
    for k in stale:
        results.setdefault(k, None)

    backup_all(keep=10)

    _atomic_write_json(METADATA_FILE, results)
    logger.info(f"💾 metadata.json 已写入: {METADATA_FILE}")


def _persist_state(
    state: dict[str, Any],
    path: Path,
    tickers: list[str],
    processed_idx: int,
    total: int,
) -> None:
    """将进度写入状态文件，并记录已处理数量。"""
    state["total"] = total
    save_state(state, path)
    logger.debug(
        f"进度已持久化：{processed_idx}/{total} 只（{path.name}）"
    )


# ════════════════════════════════════════════════════════════════════════════════
# 盘中模式：metadata 盘中字段 + financial 财报段
# ════════════════════════════════════════════════════════════════════════════════


def run_intraday(
    tickers: list[str],
    date_str: str,
    workers: int,
    limit: int,
    resume: bool = False,
) -> tuple[int, int]:
    """盘中模式：拉取 metadata 盘中字段 + financial 财报段。

    单只股票：
      1. akshare stock_individual_info_em → metadata 盘中字段（name/industry/ipo_date/out_date/is_st）
      2. akshare yjbb/financial_analysis/dividend/gdhs → financial 财报段 + 股东户数段
    两者写回各自缓存（metadata.json + financial_cache）。

    支持 --resume：跳过已完成的 ticker，从中断点继续。
    """
    if limit > 0:
        tickers = tickers[:limit]

    # ── 断点续传：加载进度，过滤已完成/失败 ticker ────────────────────────
    state_path_obj = state_path(date_str, "intraday")
    state = load_state(state_path_obj) if resume else {
        "date": date_str,
        "mode": "intraday",
        "total": len(tickers),
        "completed": [],
        "failed": [],
        "failed_reasons": {},
        "updated_at": "",
    }

    pending = get_pending(tickers, state, retry_failed=False)
    skipped = len(tickers) - len(pending)
    if skipped > 0:
        logger.info(f"🔄 断点续传：跳过已完成 {skipped} 只，剩余 {len(pending)} 只待拉取")

    cache = get_cache()
    meta_existing = _load_existing_metadata()
    completed_list: list[str] = cast("list[str]", state["completed"])

    ok_meta = 0
    ok_fin = 0
    total = len(pending)

    logger.info(
        f"🚀 盘中模式：{total} 只，日期={date_str}, workers={workers}"
        "（metadata 盘中字段 + financial 财报段+股东户数段）"
    )

    # 财报段可并发，盘中字段串行（akshare 单只接口需限流）
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                _fetch_one_financial, t, date_str, cache, include_valuation=False
            ): t
            for t in pending
        }
        for i, future in enumerate(as_completed(futures), 1):
            ticker = futures[future]
            try:
                _, fin_data = future.result()
                if fin_data:
                    ok_fin += 1
                    mark_completed(state, ticker)
                else:
                    mark_failed(state, ticker, "financial 返回空数据")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} financial 财报段获取失败: {exc}")
                mark_failed(state, ticker, str(exc)[:200])

            # 串行获取 metadata 盘中字段（同一只股票，避免 akshare 并发限流）
            meta_fields = _fetch_meta_intraday(ticker)
            if meta_fields:
                _merge_metadata_intraday(meta_existing, ticker, meta_fields)
                ok_meta += 1
            else:
                # metadata 获取失败但 financial 成功，仍标记完成（metadata 可补）
                if ticker not in completed_list:
                    mark_completed(state, ticker)

            # 限流：避免对单只股票连续多接口调用
            time.sleep(0.2)

            # 定期持久化进度
            if i % BATCH_STATE == 0 or i == total:
                _persist_state(state, state_path_obj, pending, i, total)

            # 定期差异备份
            if i % BATCH_BACKUP == 0 or i == total:
                backup_all(keep=10)
                logger.info(
                    f"💾 差异备份已执行（已处理 {i}/{total} 只）"
                )

            if i % 200 == 0 or i == total:
                logger.info(
                    f"盘中进度: {i}/{total}（metadata {ok_meta} / financial {ok_fin}）"
                )

    _persist_metadata_all(meta_existing)
    # 最终持久化进度
    state["total"] = len(tickers)
    save_state(state, state_path_obj)
    logger.info(
        f"✅ 盘中模式完成：metadata {ok_meta}/{total} 只，financial 财报段 {ok_fin}/{total} 只"
    )
    return ok_meta, total


# ════════════════════════════════════════════════════════════════════════════════
# 盘后模式：metadata 盘后字段 + financial 估值段
# ════════════════════════════════════════════════════════════════════════════════


def run_post_market(
    tickers: list[str],
    date_str: str,
    workers: int,
    limit: int,
    resume: bool = False,
) -> tuple[int, int]:
    """盘后模式：拉取 metadata 盘后字段 + financial 估值段。

    单只股票：
      1. akshare stock_zh_a_spot_em → metadata 盘后字段（pe_ttm/pb/dividend_yield/market_cap）
      2. akshare stock_value_em → financial 估值段（pe_ttm/pb/pcf_ttm/ps_ttm/分位）
      3. akshare stock_zh_a_gdhs → financial 股东户数段（与价格无关）
    两者写回各自缓存（metadata.json + financial_cache）。

    支持 --resume：跳过已完成的 ticker，从中断点继续。
    """
    if limit > 0:
        tickers = tickers[:limit]

    # ── 断点续传：加载进度，过滤已完成/失败 ticker ────────────────────────
    state_path_obj = state_path(date_str, "post_market")
    state = load_state(state_path_obj) if resume else {
        "date": date_str,
        "mode": "post_market",
        "total": len(tickers),
        "completed": [],
        "failed": [],
        "failed_reasons": {},
        "updated_at": "",
    }

    pending = get_pending(tickers, state, retry_failed=False)
    skipped = len(tickers) - len(pending)
    if skipped > 0:
        logger.info(f"🔄 断点续传：跳过已完成 {skipped} 只，剩余 {len(pending)} 只待拉取")

    cache = get_cache()
    meta_existing = _load_existing_metadata()
    completed_list: list[str] = cast("list[str]", state["completed"])

    ok_meta = 0
    ok_fin = 0
    total = len(pending)

    logger.info(
        f"🚀 盘后模式：{total} 只，日期={date_str}, workers={workers}"
        "（metadata 盘后字段 + financial 估值段+股东户数段）"
    )

    snapshot = _fetch_postmarket_snapshot()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                _fetch_one_financial, t, date_str, cache, include_valuation=True
            ): t
            for t in pending
        }
        for i, future in enumerate(as_completed(futures), 1):
            ticker = futures[future]
            try:
                _, fin_data = future.result()
                if fin_data:
                    ok_fin += 1
                    mark_completed(state, ticker)
                else:
                    mark_failed(state, ticker, "financial 返回空数据")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} financial 估值段获取失败: {exc}")
                mark_failed(state, ticker, str(exc)[:200])

            # 串行获取 metadata 盘后字段（akshare 单只接口需限流）
            meta_fields = _fetch_meta_postmarket(ticker, snapshot)
            if meta_fields:
                _merge_metadata_postmarket(meta_existing, ticker, meta_fields)
                ok_meta += 1
            else:
                if ticker not in completed_list:
                    mark_completed(state, ticker)

            time.sleep(0.2)

            # 定期持久化进度
            if i % BATCH_STATE == 0 or i == total:
                _persist_state(state, state_path_obj, pending, i, total)

            # 定期差异备份
            if i % BATCH_BACKUP == 0 or i == total:
                backup_all(keep=10)
                logger.info(
                    f"💾 差异备份已执行（已处理 {i}/{total} 只）"
                )

            if i % 200 == 0 or i == total:
                logger.info(
                    f"盘后进度: {i}/{total}（metadata {ok_meta} / financial {ok_fin}）"
                )

    _persist_metadata_all(meta_existing)
    # 最终持久化进度
    state["total"] = len(tickers)
    save_state(state, state_path_obj)
    logger.info(
        f"✅ 盘后模式完成：metadata {ok_meta}/{total} 只，financial 估值段 {ok_fin}/{total} 只"
    )
    return ok_meta, total


# ════════════════════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════════════════════


def main() -> None:
    parser = argparse.ArgumentParser(
        description="统一数据拉取：metadata.json 与 financial_cache 盘中/盘后字段合并拉取"
    )
    parser.add_argument(
        "--mode",
        type=str,
        choices=["intraday", "post_market", "full"],
        default="intraday",
        help="拉取模式：intraday=盘中（metadata 盘中字段+financial 财报段+股东户数段），"
        "post_market=盘后（metadata 盘后字段+financial 估值段+股东户数段），full=全量（盘中+盘后）",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="并发度（默认 2，与 universe 财务阶段一致；同一接口最大并发 2）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="仅拉取前 N 只（0=全量）",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="启用断点续传：跳过已完成的 ticker，从上次中断点继续",
    )
    args = parser.parse_args()

    date_str = args.date or expected_trading_day()
    tickers = _load_tickers()
    logger.info(f"📋 待拉取股票：{len(tickers)} 只（来自 metadata.json）")

    if args.mode in ("intraday", "full"):
        run_intraday(tickers, date_str, args.workers, args.limit, resume=args.resume)

    if args.mode in ("post_market", "full"):
        run_post_market(tickers, date_str, args.workers, args.limit, resume=args.resume)

    logger.info(f"✅ 统一数据拉取完成：模式={args.mode}，日期={date_str}")


if __name__ == "__main__":
    main()
