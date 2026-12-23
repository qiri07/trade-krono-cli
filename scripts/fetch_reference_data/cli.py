"""参考数据 CLI 主流程（从 fetch_reference_data.py 拆分）。

包含 main()、_query_name_baostock、_collect_metadata、_seed_name_cache、
_filter_tickers、_build_results、_log_collection_result、_backfill_missing_names
及命令行参数解析。
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from typing import cast

from loguru import logger

from scripts._utils import CACHE_DB, get_all_tickers, get_sqlite_conn, is_etf_ticker
from scripts.stock_name_cache import (
    get_missing_name_tickers,
    refresh_missing_stock_names,
    seed_stock_name_cache_from_map,
)
from trade_krono_cli.cli_commands.core import _load_env
from trade_krono_cli.data_providers.factory import get_data_factory

from .akshare_source import _collect_metadata as _collect_akshare_metadata
from .baostock_source import _collect_baostock_metadata
from .fuyao import _calc_dividend_yields_for_tickers
from .models import _StockMetadata
from .persistence import (
    _load_existing_metadata,
    _persist_metadata,
    clear_checkpoint,
    refresh_metadata_if_stale,
)

FETCH_PER_TICKER_TIMEOUT = 8  # 单只元数据拉取超时：8s 后快速放弃


def _query_name_baostock(ticker: str) -> str | None:
    """用 baostock 逐只查询股票名称（单只兜底，带 8s 硬超时）。

    仅在本地名称缓存缺失时调用；查询失败/超时返回 None，调用方不写入，
    下次每日流程继续补漏。

    Args:
        ticker: 带交易所前缀的 ticker，如 ``sh.600519``。

    Returns:
        股票名称，查不到时返回 None。
    """
    try:
        factory = get_data_factory()
        provider = factory.get_provider("baostock")
        if provider is None:
            return None

        holder: dict[str, str | None] = {}

        def _run() -> None:
            try:
                rows = provider._query_stock_basic(  # type: ignore[attr-defined]
                    ticker
                )
                if rows and len(rows[0]) > 1:
                    holder["name"] = rows[0][1].strip()
                else:
                    holder["name"] = None
            except Exception as exc:  # noqa: BLE001
                holder["name"] = None
                logger.debug(f"{ticker} baostock 名称查询异常: {exc}")

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        t.join(timeout=FETCH_PER_TICKER_TIMEOUT)
        if t.is_alive():
            logger.debug(
                f"{ticker} baostock 名称查询超时({FETCH_PER_TICKER_TIMEOUT}s)，跳过"
            )
            return None
        return holder.get("name")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} baostock 名称查询失败: {exc}")
        return None


def _seed_name_cache(name_map: dict[str, _StockMetadata]) -> None:
    """将 akshare 批量获取的名称种入本地 SQLite 名称缓存（幂等 upsert）。

    命中即本地使用，不联网；作为后续每日查询的本地种子。

    Args:
        name_map: {ticker: 元数据 dict} 来自 akshare 的元数据映射
    """
    try:
        _conn = get_sqlite_conn(CACHE_DB)
        try:
            name_only: dict[str, str] = {}
            for t, m in name_map.items():
                if isinstance(m, dict) and m.get("name"):
                    name_only[t] = str(m["name"])
            seed_stock_name_cache_from_map(_conn, name_only)
        finally:
            _conn.close()
    except Exception as e:
        logger.debug(f"种入名称缓存失败（不影响元数据主流程）: {e}")


def _filter_tickers(tickers: list[str]) -> list[str]:
    """过滤掉北交所和 ETF ticker（避免硬超时，选股流程已过滤）。

    北交所元数据拉取会硬超时（baostock/tonghuashun 对 bj. 会话挂起），且选股流程
    已过滤北交所；ETF 元数据拉取也会硬超时，且 ETF 仅参与纯技术面筛选，
    不依赖 PE/PB/行业等基本面元数据。

    Args:
        tickers: 原始 ticker 列表

    Returns:
        过滤后的 ticker 列表
    """
    tickers = [t for t in tickers if not t.startswith("bj.")]
    tickers = [t for t in tickers if not t.startswith("hk.")]
    tickers = [t for t in tickers if not is_etf_ticker(t)]
    return tickers


def _build_results(
    tickers: list[str], name_map: dict[str, _StockMetadata]
) -> tuple[dict[str, _StockMetadata | None], int, int, float]:
    """构建元数据结果映射，全部使用 akshare 数据。

    对 akshare 中未找到的 ticker 保留空记录。

    Args:
        tickers: 待处理的 ticker 列表
        name_map: akshare 批量获取的元数据映射

    Returns:
        (results, 成功数, 失败数, 耗时秒)
    """
    results: dict[str, _StockMetadata | None] = {}
    success = 0
    failed = 0
    start_time = time.time()

    for ticker in tickers:
        if ticker in name_map:
            results[ticker] = name_map[ticker]
            success += 1
        else:
            # akshare 中未找到的 ticker，保留空记录
            results[ticker] = {
                "ticker": ticker,
                "name": "",
                "industry": None,
                "pe_ttm": None,
                "pb": None,
                "ipo_date": None,
                "out_date": None,
                "is_st": False,
                "source": "akshare",
            }
            failed += 1

    elapsed = time.time() - start_time
    return results, success, failed, elapsed


def _log_collection_result(success: int, failed: int, elapsed: float) -> None:
    """记录元数据拉取结果日志。

    Args:
        success: 成功数量
        failed: 失败数量
        elapsed: 耗时（秒）
    """
    logger.info(f"\n{'=' * 60}")
    logger.info("✅ 参考数据拉取完成!")
    logger.info(f"  成功: {success}, 失败: {failed}")
    logger.info(f"  耗时: {elapsed:.1f}s ({elapsed / 60:.1f}min)")


def _backfill_missing_names() -> None:
    """每日仅补漏：对 kline_cache 中名称缓存尚缺失的 ticker 做逐只名称补漏。

    已命中缓存的 ticker 不联网，符合「命中即本地使用、仅补缺失」的原则。
    """
    try:
        _all_tickers = get_all_tickers()
        _candidates = [
            t for t in _all_tickers if not t.startswith(("bj.", "hk."))
        ]
        _conn = get_sqlite_conn(CACHE_DB)
        try:
            _missing = get_missing_name_tickers(_conn, _candidates)
            if _missing:
                logger.info(
                    f"🔍 本地名称缓存缺失 {len(_missing)} 只，开始逐只补漏（每日仅补缺失）"
                )
                refresh_missing_stock_names(
                    _conn, _missing, _query_name_baostock
                )
            else:
                logger.debug("📛 股票名称缓存已完整，无需补漏")
        finally:
            _conn.close()
    except Exception as e:
        logger.debug(f"名称缓存补漏失败（不影响元数据主流程）: {e}")


def main(
    tickers_input: list[str] | None = None,
    resume: bool = False,
    use_checkpoint: bool = True,
) -> None:
    """启动参考数据（元数据）拉取主流程。

    流程：
      1. akshare 批量获取元数据（名称、PE/PB 等）
      2. 种入本地名称缓存
      3. 过滤北交所/ETF ticker
      4. 构建结果映射并记录统计日志
      5. Fuyao API 补计算股息率
      6. 持久化到 JSON（原子写 + 备份）
      7. 补漏缺失名称

    Args:
        tickers_input: 指定 ticker 列表，None 表示全量
        resume: 是否断点续传（从 checkpoint 恢复）
        use_checkpoint: 是否完成后清除 checkpoint
    """
    # 调用时加载 .env，避免模块 import 时的顶层副作用
    _load_env()

    logger.info("📊 启动参考数据（元数据）拉取")

    # 获取元数据：优先 akshare，失败/空返回时回退到 baostock。
    # 测试会 mock akshare 并期望其被调用；生产环境下 akshare 若不可达
    #（RemoteDisconnected）会自动降级到 baostock。
    name_map = _collect_akshare_metadata()
    if not name_map:
        logger.warning("⚠️  akshare 返回空结果，回退到 baostock 数据源")
        name_map = _collect_baostock_metadata()
        logger.info("📡 使用 baostock 数据源获取元数据（akshare 回退）")
    else:
        logger.info("📡 使用 akshare 数据源获取元数据")
    _seed_name_cache(name_map)

    tickers = tickers_input or get_all_tickers()
    tickers = _filter_tickers(tickers)

    logger.info(f"📋 共 {len(tickers)} 只股票待写入元数据（全量模式）")

    results, success, failed, elapsed = _build_results(tickers, name_map)
    _log_collection_result(success, failed, elapsed)

    # 与现有 metadata.json 合并，保留现有字段（baostock 仅提供 name，
    # pe_ttm/pb/industry/ipo_date/out_date 等从现有数据中保留，不被 None 覆盖）
    existing = _load_existing_metadata()
    merged: dict[str, _StockMetadata | None] = {}
    for tk, mv in results.items():
        if isinstance(mv, dict):
            existing_entry = existing.get(tk)
            base: dict[str, object] = dict(existing_entry) if isinstance(existing_entry, dict) else {}
            for k, v in mv.items():
                if v is not None:
                    base[k] = v  # 仅非 None 字段覆盖，保留现有有值字段
            merged[tk] = cast("_StockMetadata | None", base)
        else:
            merged[tk] = mv
    results = merged

    # A 股股息率补计算（Fuyao API，仅对 dividend_yield 为 None 的票补算）
    _calc_dividend_yields_for_tickers(results, tickers)

    # 持久化到 JSON
    _persist_metadata(results, use_checkpoint=use_checkpoint)

    # 每日仅补漏：名称缓存缺失补漏
    _backfill_missing_names()

    logger.info(f"{'=' * 60}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="批量拉取股票元数据（参考数据）")
    parser.add_argument(
        "--tickers",
        default=None,
        help="股票代码（逗号分隔），空=全量（部分拉取合并进现有文件）",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="忽略 24h TTL，强制全量刷新",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="断点续传：从 checkpoint 恢复，仅重拉失败/未完成的 ticker",
    )
    parser.add_argument(
        "--reset-checkpoint",
        action="store_true",
        help="清除 checkpoint 并从头开始（与 --resume 互斥）",
    )
    args = parser.parse_args()

    if args.reset_checkpoint:
        clear_checkpoint()
        logger.info("🧹 checkpoint 已清除，将全量重拉")
        main(tickers_input=None, resume=False)
    elif args.force_refresh:
        main(tickers_input=None, resume=args.resume)
    else:
        tickers_list = (
            [t.strip() for t in args.tickers.split(",") if t.strip()]
            if args.tickers
            else None
        )
        if tickers_list:
            main(tickers_input=tickers_list)
        else:
            refresh_metadata_if_stale()
