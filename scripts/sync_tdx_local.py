"""scripts.sync_tdx_local — 检查本地通达信数据并导入转 QFQ（若可用）。

在每日流程 sync 步骤前运行，检查本地通达信 vipdoc 目录是否有最新数据：
- 读取若干样本 .day 文件的最新日期（仅 A 股样本）
- 若最新日期 >= 期望交易日（或前一交易日），说明本地数据是最新的
- 则两阶段导入 A 股并转前复权：
  Phase 1（优先）补齐今日数据（缓存 end < 期望交易日的 A 股）；
  Phase 2 补齐缓存中完全无数据的 A 股（早期历史回填走 --full-backfill）
- 仅导入 A 股（沪深主板/创业板/科创板），ETF/基金/债券/北交所不导入
- 输出已处理的 ticker 列表到 JSON，供后续 sync 步骤跳过

全量补齐模式（--full-backfill）：
- 本地 TDX 已拉取自 2000 年开始的 A 股全量数据
- 对比项目缓存中 adjustflag='0' 的最早日期，若缓存为空或最早日期晚于
  --start-date（缺省 2000-01-01），则从 TDX 导入从起始日期开始的全量数据，
  并转前复权，用于补齐项目缓存的早期历史数据

若本地数据不可用或不够新，直接退出（exit 0），由后续 sync 步骤走联网数据源。
用法：
    uv run python scripts/sync_tdx_local.py                                          # dry-run，只体检不写库
    uv run python scripts/sync_tdx_local.py --apply                                  # 实际导入并转换（仅增量/最新）
    uv run python scripts/sync_tdx_local.py --apply --full-backfill --start-date 2000-01-01  # 全量补齐到 2000 年
    uv run python scripts/sync_tdx_local.py --apply --vipdoc-dir /path/to/vipdoc
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from loguru import logger

# 复用 import_tdx_day 的核心函数
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts._utils import expected_trading_day
from scripts.convert_tdx_to_qfq import convert_tdx_to_qfq
from scripts.import_tdx_day import discover_tickers, import_tdx_day, parse_day_file
from trade_krono_cli.cache import Cache
from trade_krono_cli.logger import setup_logger

# 默认通达信 vipdoc 目录
_DEFAULT_VIPDOC_DIR = Path("/home/onai/.local/share/tdxcfv/drive_c/tc/vipdoc")
# 样本检查的股票数量（每市场随机抽取）
_SAMPLE_PER_MARKET = 5
# 结果输出文件
_OUTPUT_FILE = Path("outputs/results/tdx_sync_result.json")
# 全量补齐缺省起始日期
_DEFAULT_BACKFILL_START = "2000-01-01"


def _get_tdx_latest_date(
    vipdoc_dir: Path,
    markets: list[str],
    ticker_filter: Callable[[str], bool] | None = None,
) -> str | None:
    """抽样检查 TDX 数据的最新日期。

    从每个市场随机抽取 _SAMPLE_PER_MARKET 只股票，读取其 .day 文件最后一条记录的日期，
    取所有样本中的最大日期作为 TDX 整体最新日期。
    ticker_filter 非空时仅统计满足过滤条件的样本（如仅 A 股）。
    """
    latest_dates: list[str] = []
    for market in markets:
        tickers_files = discover_tickers(vipdoc_dir, market)
        if ticker_filter is not None:
            tickers_files = [(t, f) for t, f in tickers_files if ticker_filter(t)]
        if not tickers_files:
            logger.debug(f"市场 {market}: 无 .day 文件")
            continue
        # 随机抽样（为确定性，取首尾）
        import random
        random.seed(42)
        sample = random.sample(tickers_files, min(_SAMPLE_PER_MARKET, len(tickers_files)))
        for _ticker, file_path in sample:
            try:
                records = parse_day_file(file_path)
                if records:
                    last_date_int = records[-1][0]
                    date_str = str(last_date_int)
                    if len(date_str) == 8:
                        latest_dates.append(f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}")
            except Exception as e:
                logger.debug(f"读取 {file_path} 失败: {e}")
    if not latest_dates:
        return None
    return max(latest_dates)


def _is_a_share_ticker(ticker: str) -> bool:
    """判断是否 A 股（沪深主板/创业板/科创板）。

    排除 ETF（sh.5*/sz.15*/sz.16*）、基金、债券（sh.1*/sz.1*）与北交所（bj.*）。
    """
    market, _, code = ticker.partition(".")
    if market == "sh":
        return code.startswith("6")  # 600/601/603/605/688/689
    if market == "sz":
        # 000-003 主板/中小板，300/301 创业板；399xxx 为深证指数，不导入
        return code.startswith("0") or (code.startswith("3") and not code.startswith("399"))
    return False  # bj 及其他市场不导入


def _cache_latest_end(cache: Cache, ticker: str) -> str | None:
    """查询缓存中该 ticker 的最新 K 线 end 日期（无记录返回 None）。"""
    row = cache._query_one(
        "SELECT MAX(end) FROM kline_cache WHERE ticker=? AND freq='d'",
        (ticker,),
    )
    return row[0] if row and row[0] else None


def _cache_earliest_start(cache: Cache, ticker: str) -> str | None:
    """查询缓存中该 ticker 原始不复权数据（adjustflag='0'）的最早 start 日期。"""
    row = cache._query_one(
        "SELECT MIN(start) FROM kline_cache WHERE ticker=? AND freq='d' AND adjustflag='0'",
        (ticker,),
    )
    return row[0] if row and row[0] else None


def _is_tdx_fresh(vipdoc_dir: Path, expected_date: str, tolerance_days: int = 1) -> tuple[bool, str | None]:
    """判断 TDX 数据是否足够新。

    Args:
        vipdoc_dir: 通达信 vipdoc 目录
        expected_date: 期望交易日（YYYY-MM-DD）
        tolerance_days: 容忍天数，TDX 数据最新日期 >= expected_date - tolerance_days 视为新鲜

    Returns:
        (是否新鲜, TDX最新日期字符串或None)
    """
    markets = ["sh", "sz"]
    latest = _get_tdx_latest_date(
        vipdoc_dir,
        markets,
        ticker_filter=_is_a_share_ticker,
    )
    if latest is None:
        return False, None
    try:
        latest_dt = datetime.strptime(latest, "%Y-%m-%d").date()
        expected_dt = datetime.strptime(expected_date, "%Y-%m-%d").date()
        min_acceptable = expected_dt - timedelta(days=tolerance_days)
        return latest_dt >= min_acceptable, latest
    except ValueError:
        return False, latest


def _get_cache_earliest_date(cache: Cache, ticker: str) -> str | None:
    """查询缓存中 adjustflag='0' 的最早日期。

    返回该 ticker 在 kline_cache 中原始不复权数据的最早 start 日期。
    若无任何记录则返回 None。
    """
    row = cache._query_one(
        "SELECT MIN(start) FROM kline_cache WHERE ticker=? AND freq='d' AND adjustflag='0'",
        (ticker,),
    )
    if row and row[0]:
        return row[0]
    return None


def _need_full_backfill(cache: Cache, ticker: str, start_date: str) -> bool:
    """判断是否需要全量补齐。

    缓存为空，或缓存最早日期晚于 start_date（即缺少 start_date 及更早数据），
    均视为需要补齐。
    """
    earliest = _get_cache_earliest_date(cache, ticker)
    if earliest is None:
        return True
    return earliest > start_date


def _full_backfill_to_start_date(
    vipdoc_dir: Path,
    apply: bool,
    markets: list[str],
    start_date: str,
    tickers: list[str] | None = None,
) -> dict[str, int]:
    """全量补齐：对比项目缓存，将缺少 start_date 及更早数据的 ticker 从 TDX 导入并转 QFQ。

    仅处理 TDX 本地有 .day 文件且缓存缺失/过晚的 ticker。
    """
    cache = Cache()
    try:
        # 发现 TDX 中所有可用的 ticker（仅 A 股，排除 ETF/基金/债券/北交所）
        all_tdx: list[tuple[str, Path]] = []
        for m in ("sh", "sz"):
            all_tdx.extend(discover_tickers(vipdoc_dir, m))
        all_tdx = [(t, p) for t, p in all_tdx if _is_a_share_ticker(t)]

        if tickers:
            ticker_set = set(tickers)
            all_tdx = [(t, p) for t, p in all_tdx if t in ticker_set]

        # 筛选出需要补齐的 ticker
        todo: list[tuple[str, Path]] = []
        already_ok: list[str] = []
        for ticker, file_path in all_tdx:
            if _need_full_backfill(cache, ticker, start_date):
                todo.append((ticker, file_path))
            else:
                already_ok.append(ticker)

        if not todo:
            logger.info(f"全量补齐：全部 {len(all_tdx)} 只 ticker 缓存已满足 {start_date} 起点，无需补齐")
            return {"imported": 0, "converted": 0, "skipped": len(already_ok), "failed": 0}

        logger.info(
            f"全量补齐：共 {len(all_tdx)} 只 TDX ticker，需补齐 {len(todo)} 只，已满足 {len(already_ok)} 只"
        )

        todo_tickers = [t for t, _ in todo]

        if not apply:
            logger.info(f"[dry-run] 全量补齐将导入并转 {len(todo)} 只 ticker，起始日期 {start_date}")
            return {"imported": len(todo), "converted": len(todo), "skipped": len(already_ok), "failed": 0}

        # 1. 从 TDX 导入原始不复权数据
        raw_stats = import_tdx_day(
            vipdoc_dir=vipdoc_dir,
            market="a" if len(markets) == 3 else markets[0],
            apply=True,
            tickers=todo_tickers,
        )
        logger.info(f"TDX 全量原始导入: {raw_stats}")

        # 2. 转前复权（overwrite 确保用本地 TDX 数据覆盖旧的缺口数据）
        qfq_stats = convert_tdx_to_qfq(
            cache=cache,
            apply=True,
            market="a" if len(markets) == 3 else markets[0],
            tickers=todo_tickers,
            mode="overwrite",
        )
        logger.info(f"TDX 全量前复权转换: {qfq_stats}")

        return {
            "imported": raw_stats["imported"],
            "converted": qfq_stats["imported"],
            "skipped": raw_stats["skipped"] + qfq_stats["skipped"] + len(already_ok),
            "failed": raw_stats["failed"] + qfq_stats["failed"],
        }
    finally:
        cache.close()


def _import_tdx_and_convert(
    vipdoc_dir: Path,
    apply: bool,
    markets: list[str],
    tickers: list[str] | None = None,
    expected: str = "",
    start_date: str = _DEFAULT_BACKFILL_START,
) -> dict[str, int]:
    """两阶段导入 A 股 TDX 数据并转 QFQ。

    Phase 1（优先）：缓存缺今日数据（end < expected）的 A 股，从 TDX 导入；
    Phase 2：其余 A 股中缓存最早日期晚于 start_date 的，补齐全量历史。
    ETF/基金/债券/北交所不导入。
    """
    # 发现沪深全部 .day 文件并过滤为 A 股
    all_files: list[tuple[str, Path]] = []
    for m in ("sh", "sz"):
        all_files.extend(discover_tickers(vipdoc_dir, m))
    if tickers:
        ticker_set = set(tickers)
        all_files = [(t, p) for t, p in all_files if t in ticker_set]
    a_files = [(t, p) for t, p in all_files if _is_a_share_ticker(t)]
    logger.info(
        f"TDX 发现 {len(all_files)} 个 .day 文件，其中 A 股 {len(a_files)} 只"
        "（已排除 ETF/基金/债券/北交所）"
    )

    if not apply:
        logger.info(f"[dry-run] 将导入 {len(a_files)} 只 A 股")
        return {"imported": len(a_files), "converted": len(a_files), "skipped": 0, "failed": 0}

    cache = Cache()
    try:
        # ── Phase 1: 今日数据优先 ──
        missing_today: list[str] = []
        for ticker, _ in a_files:
            end = _cache_latest_end(cache, ticker)
            if end is None or end < expected:
                missing_today.append(ticker)
        logger.info(
            f"Phase 1（今日数据）: {len(a_files)} 只 A 股中 "
            f"{len(missing_today)} 只缺今日数据（end < {expected}），优先导入"
        )

        imported = 0
        failed = 0
        if missing_today:
            raw_stats = import_tdx_day(
                vipdoc_dir=vipdoc_dir,
                market="a",
                apply=True,
                tickers=missing_today,
            )
            imported += raw_stats["imported"]
            failed += raw_stats["failed"]
            logger.info(f"TDX 今日数据原始导入: {raw_stats}")

        # ── Phase 2: 缓存完全缺失的 A 股补齐 ──
        # 仅补「缓存中无任何数据」的股票；已有数据但早期历史不足的，
        # 属一次性历史回填范畴，由显式 --full-backfill 处理，不进每日流程。
        missing_full: list[str] = []
        done = set(missing_today)
        for ticker, _ in a_files:
            if ticker in done:
                continue  # Phase 1 已导入
            if _cache_latest_end(cache, ticker) is None:
                missing_full.append(ticker)
        logger.info(f"Phase 2（缺失补齐）: {len(missing_full)} 只缓存完全缺失的 A 股")

        if missing_full:
            raw_stats2 = import_tdx_day(
                vipdoc_dir=vipdoc_dir,
                market="a",
                apply=True,
                tickers=missing_full,
            )
            imported += raw_stats2["imported"]
            failed += raw_stats2["failed"]
            logger.info(f"TDX 全量补齐原始导入: {raw_stats2}")

        # ── 转前复权：missing_today 和 missing_full 均用 skip，
        # 已有 adjustflag='1' 数据则跳过，避免删除已有数据后重新全量拉取；
        # 无 QFQ 数据时仍会从源获取全历史前复权并写入 ──
        qfq_stats_today = convert_tdx_to_qfq(
            cache=cache,
            apply=True,
            market="a",
            tickers=missing_today,
            mode="skip",
        )
        qfq_stats_full = convert_tdx_to_qfq(
            cache=cache,
            apply=True,
            market="a",
            tickers=missing_full,
            mode="skip",
        )

        logger.info(
            f"TDX 前复权转换：missing_today(skip) 导入 {qfq_stats_today['imported']} 只, "
            f"跳过 {qfq_stats_today['skipped']} 只, 失败 {qfq_stats_today['failed']} 只; "
            f"missing_full(skip) 导入 {qfq_stats_full['imported']} 只, "
            f"跳过 {qfq_stats_full['skipped']} 只, 失败 {qfq_stats_full['failed']} 只"
        )

        qfq_stats = {
            "imported": qfq_stats_today["imported"] + qfq_stats_full["imported"],
            "skipped": qfq_stats_today["skipped"] + qfq_stats_full["skipped"],
            "failed": qfq_stats_today["failed"] + qfq_stats_full["failed"],
        }

        return {
            "imported": imported,
            "converted": qfq_stats["imported"],
            "skipped": len(a_files) - imported,
            # QFQ 转写失败（外部网络问题）不导致整个步骤失败，仅单独记录
            "failed": failed,
            "qfq_failed": qfq_stats["failed"],
        }
    finally:
        cache.close()


def _update_sync_plan(handled_tickers: list[str]) -> None:
    """更新 sync_plan JSON，移除已由 TDX 处理的 tickers。

    这样后续 sync 步骤只会拉取剩余未处理的股票。
    """
    plan_path = Path(f"outputs/results/sync_plan_{datetime.now().strftime('%Y%m%d')}.json")
    if not plan_path.exists():
        logger.debug(f"未找到 sync plan: {plan_path}")
        return
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        fetch_kline = plan.get("plan", {}).get("fetch_kline", {})
        tickers = fetch_kline.get("tickers", [])
        # 移除已处理的
        remaining = [t for t in tickers if t not in handled_tickers]
        fetch_kline["tickers"] = remaining
        # 更新 reasons
        reasons = fetch_kline.get("reasons", {})
        reasons["failed"] = [t for t in reasons.get("failed", []) if t not in handled_tickers]
        reasons["need_today"] = [t for t in reasons.get("need_today", []) if t not in handled_tickers]
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(f"已更新 sync plan: 移除 {len(tickers) - len(remaining)} 只已由 TDX 处理，剩余 {len(remaining)} 只")
    except Exception as e:
        logger.warning(f"更新 sync plan 失败: {e}")


def _get_tdx_handled_tickers(vipdoc_dir: Path, markets: list[str], tickers: list[str] | None = None) -> list[str]:
    """获取 TDX 本地有数据的 ticker 列表（用于更新 sync plan）。仅返回 A 股。"""
    handled: list[str] = []
    for m in markets:
        found = discover_tickers(vipdoc_dir, m)
        if tickers:
            found = [(t, p) for t, p in found if t in tickers]
        # 仅保留 A 股，排除 ETF/债券/指数/北交所/港股
        handled.extend([t for t, _ in found if _is_a_share_ticker(t)])
    return handled


def sync_tdx_local(
    vipdoc_dir: Path = _DEFAULT_VIPDOC_DIR,
    apply: bool = False,
    tolerance_days: int = 1,
    markets: list[str] | None = None,
    tickers: list[str] | None = None,
    full_backfill: bool = False,
    start_date: str = _DEFAULT_BACKFILL_START,
) -> int:
    """主流程入口。返回 exit code（0=成功/跳过，非0=失败）。

    Args:
        vipdoc_dir: 通达信 vipdoc 目录路径。
        apply: 是否实际写入缓存，False 时仅 dry-run。
        tolerance_days: TDX 数据新鲜度容忍天数。
        markets: 市场列表，缺省 ["sh", "sz", "bj"]。
        tickers: 只处理指定股票列表，None 时处理全部。
        full_backfill: 是否启用全量补齐模式（补齐到 start_date）。
        start_date: 全量补齐的起始日期，缺省 "2000-01-01"。
    """
    setup_logger()

    expected = expected_trading_day()
    logger.info(f"期望交易日: {expected}")

    # 1. 检查 vipdoc 目录
    if not vipdoc_dir.exists():
        logger.info(f"TDX vipdoc 目录不存在: {vipdoc_dir}，跳过本地同步，走联网数据源")
        return 0

    target_markets = markets or ["sh", "sz", "bj"]

    # 2. 全量补齐模式：对比项目缓存，补齐缺少 start_date 及更早数据的 ticker
    if full_backfill:
        logger.info(f"🔄 全量补齐模式：起始日期 {start_date}")
        stats = _full_backfill_to_start_date(
            vipdoc_dir=vipdoc_dir,
            apply=apply,
            markets=target_markets,
            start_date=start_date,
            tickers=tickers,
        )
        handled = _get_tdx_handled_tickers(vipdoc_dir, target_markets, tickers)
        if apply and handled:
            _update_sync_plan(handled)
        result = {
            "status": "success" if stats["failed"] == 0 else "partial",
            "mode": "full_backfill",
            "start_date": start_date,
            "expected_date": expected,
            "tdx_latest_date": _get_tdx_latest_date(vipdoc_dir, target_markets),
            "markets": target_markets,
            "stats": stats,
            "handled_tickers": handled,
            "applied": apply,
        }
        _OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        _OUTPUT_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(f"结果已写入: {_OUTPUT_FILE}")
        return 0 if stats["failed"] == 0 else 1

    # 3. 增量模式：检查 TDX 数据新鲜度，若足够新则导入最新数据并转 QFQ
    is_fresh, latest = _is_tdx_fresh(vipdoc_dir, expected, tolerance_days)
    if not is_fresh:
        logger.info(f"TDX 数据不够新（最新: {latest}，期望: {expected}），跳过本地同步，走联网数据源")
        return 0

    logger.info(f"✅ TDX 数据新鲜（最新: {latest} >= {expected} - {tolerance_days}天），开始本地导入+转换")

    stats = _import_tdx_and_convert(
        vipdoc_dir, apply, target_markets, tickers, expected=expected
    )

    # 4. 获取已处理的 ticker 并更新 sync plan
    handled = _get_tdx_handled_tickers(vipdoc_dir, target_markets, tickers)
    if apply and handled:
        _update_sync_plan(handled)

    # 5. 输出结果 JSON
    result = {
        "status": "success" if stats["failed"] == 0 else "partial",
        "mode": "incremental",
        "expected_date": expected,
        "tdx_latest_date": latest,
        "markets": target_markets,
        "stats": stats,
        "handled_tickers": handled,
        "applied": apply,
    }
    _OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    _OUTPUT_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"结果已写入: {_OUTPUT_FILE}")

    return 0 if stats["failed"] == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="检查本地通达信数据并导入转 QFQ（若可用）")
    parser.add_argument(
        "--vipdoc-dir",
        default=str(_DEFAULT_VIPDOC_DIR),
        help="通达信 vipdoc 目录路径",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="实际导入并转换（默认 dry-run）",
    )
    parser.add_argument(
        "--tolerance-days",
        type=int,
        default=1,
        help="TDX 数据新鲜度容忍天数（默认 1，即最新日期 >= 期望交易日-1）",
    )
    parser.add_argument(
        "--market",
        default="a",
        choices=["a", "sh", "sz", "bj"],
        help="市场范围（默认 a=沪深北）",
    )
    parser.add_argument(
        "--tickers",
        default="",
        help='只处理指定股票，逗号分隔',
    )
    parser.add_argument(
        "--full-backfill",
        action="store_true",
        help="启用全量补齐模式：对比项目缓存，补齐缺少 --start-date 及更早数据的 ticker",
    )
    parser.add_argument(
        "--start-date",
        default=_DEFAULT_BACKFILL_START,
        help=f"全量补齐的起始日期（缺省 {_DEFAULT_BACKFILL_START}）",
    )
    args = parser.parse_args()

    target_markets = ["sh", "sz", "bj"] if args.market == "a" else [args.market]
    only = [t.strip() for t in args.tickers.split(",") if t.strip()] or None

    return sync_tdx_local(
        vipdoc_dir=Path(args.vipdoc_dir),
        apply=args.apply,
        tolerance_days=args.tolerance_days,
        markets=target_markets,
        tickers=only,
        full_backfill=args.full_backfill,
        start_date=args.start_date,
    )


if __name__ == "__main__":
    sys.exit(main())
