"""fill_missing 选股 — CLI 入口。

主流程：补齐失败股票历史数据 + 今日增量同步。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from loguru import logger

from scripts._utils import (
    get_provider_chain,
    get_sqlite_conn,
    is_bse_code,
    is_etf_ticker,
    market_key,
)
from scripts.fill_missing.constants import CACHE_DB, FETCH_TIMEOUT, WORKERS
from scripts.fill_missing.dates import get_expected_date, get_today_date
from scripts.fill_missing.db_queries import (
    _has_sufficient_history,
    _has_today_data,
    get_failed_tickers,
)
from scripts.fill_missing.fetch import (
    fetch_full_range,
    fetch_today_incremental,
)
from scripts.fill_missing.plan import load_sync_plan
from scripts.fill_missing.progress import (
    _flush_completed,
    _load_completed_tickers,
    _load_failed_tickers,
    _mark_completed,
    _mark_failed,
)
from scripts.fill_missing.report import fetch_missing_report, print_missing_report
from trade_krono_cli.data_providers.factory import get_data_factory


def _is_eligible_ticker(ticker: str) -> bool:
    """判断 ticker 是否在 fill_missing 的拉取范围内。

    ETF 由 scripts/etf_history_sync.py 统一拉取，在此剔除；北交所（bj.）
    与选股流程保持一致剔除。港股（hk.）由市场范围过滤（_in_market_scope）
    统一处理，不在此处剔除。

    Args:
        ticker: 带交易所前缀的 ticker，如 "sh.600519" / "hk.00700" / "bj.920001"。

    Returns:
        True 表示应由本脚本拉取，False 表示剔除。
    """
    return (
        not is_etf_ticker(ticker)
        and not is_bse_code(ticker.split(".")[-1])
    )


# --markets 可选取值 → 展示名（"all" 表示本脚本可拉取的全部市场）
_MARKET_LABELS: dict[str, str] = {
    "a": "A股",
    "hk": "港股",
    "etf": "ETF",
    "bse": "北交所",
}


def parse_markets(raw: str) -> frozenset[str]:
    """解析 ``--markets`` 取值（逗号分隔，如 ``a`` / ``a,hk`` / ``all``）。

    Args:
        raw: 命令行原始字符串。

    Returns:
        市场键集合；``{"all"}`` 表示不限制。

    Raises:
        ValueError: 出现不支持的市场键。
    """
    tokens = {t.strip().lower() for t in raw.split(",") if t.strip()}
    if not tokens or "all" in tokens:
        return frozenset({"all"})
    unknown = tokens - set(_MARKET_LABELS)
    if unknown:
        raise ValueError(
            f"不支持的 --markets 取值: {sorted(unknown)}（可选 all/a/hk/etf/bse）"
        )
    return frozenset(tokens)


def _markets_arg(raw: str) -> frozenset[str]:
    """argparse 类型转换：把 ``--markets`` 字符串转成市场键集合。"""
    try:
        return parse_markets(raw)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _in_market_scope(ticker: str, markets: frozenset[str] | None) -> bool:
    """判断 ticker 是否落在 ``--markets`` 指定的市场范围内。"""
    if not markets or "all" in markets:
        return True
    return market_key(ticker) in markets


def _market_scope_label(markets: frozenset[str] | None) -> str:
    """生成市场范围的中文说明（用于日志）。"""
    if not markets or "all" in markets:
        return "全部可拉取市场（A股 + 港股，ETF/北交所另由专属脚本处理）"
    return " + ".join(_MARKET_LABELS[m] for m in sorted(markets))


def main(
    plan_path: str | None = None,
    dry_run: bool = False,
    no_incremental: bool = False,
    backup: bool = True,
    max_retries: int = 3,
    retry_delay: float = 10.0,
    markets: frozenset[str] | None = None,
) -> None:
    """主流程：补齐失败股票历史数据 + 今日增量同步。

    Args:
        plan_path: 补拉计划 JSON 路径（由 scripts/check_data_status.py 生成）；缺省时全库扫描。
        dry_run: 仅打印补拉清单，不写缓存。
        no_incremental: 禁用增量合并，改为全量覆盖（重拉完整历史段）。
        backup: 写入前是否自动备份核心数据文件（默认 True）。
        max_retries: 单只股票拉取失败后的最大重试次数（默认 3 次）。
        retry_delay: 单只股票重试前的等待间隔（秒，默认 10 秒）。
        markets: 市场范围（``{"all"}`` / ``{"a"}`` / ``{"hk"}`` 等）；缺省不限，
            用于按「A股 → 港股 → ETF」顺序分段拉取。
    """
    scope = markets or frozenset({"all"})
    print(f"ℹ️  市场范围: {_market_scope_label(scope)}")
    if "etf" in scope:
        print("   ⚠️  ETF 不在本脚本拉取范围，请改用 scripts/etf_history_sync.py")

    def _fetch_with_retry(
        fetch_fn,
        factory,
        ticker: str,
        provider_chain: list[str],
        max_retries: int,
        retry_delay: float,
    ) -> tuple[str, int, str]:
        """带重试的 fetch，失败后等待 retry_delay 秒后重试最多 max_retries 次。"""
        provider, n_rows, detail = fetch_fn(factory, ticker, provider_chain)
        if provider not in ("timeout", "failed"):
            return provider, n_rows, detail

        for attempt in range(1, max_retries + 1):
            print(
                f"  ⏳ {ticker} 拉取失败 ({detail[:60]}), {retry_delay:.0f}s 后重试 ({attempt}/{max_retries})"
            )
            time.sleep(retry_delay)
            provider, n_rows, detail = fetch_fn(factory, ticker, provider_chain)
            if provider not in ("timeout", "failed"):
                return provider, n_rows, detail

        return provider, n_rows, detail

    # ── 前置步骤：数据安全备份（在任何写入操作前自动备份）─────────────────
    # 检查是否已由 flow_runner 的 backup step 完成（通过环境变量标记），
    # 避免 standalone 运行时与 flow_runner 备份重复
    backup_done = os.getenv("TRADE_KRONO_BACKUP_DONE", "0") == "1"
    if backup and not dry_run and not backup_done:
        from scripts.backup_cache import backup_all

        backup_all(keep=10)
        # 标记备份已完成，后续流程可直接跳过
        if not dry_run:
            os.environ["TRADE_KRONO_BACKUP_DONE"] = "1"

    # ── 第一步：检查当前缺失情况 ─────────────────────────────
    print_missing_report(fetch_missing_report())

    # 补拉来源：优先读计划 JSON，缺省回退到全库扫描
    if plan_path:
        plan_failed, plan_need_today, plan_is_up_to_date = load_sync_plan(plan_path)
    else:
        plan_failed, plan_need_today, plan_is_up_to_date = [], [], False

    # ETF 从本脚本剔除：ETF 统一由 scripts/etf_history_sync.py 拉取。
    # 港股由 akshare_hk 逐只拉取，单只较慢且常需重试，但用户明确要求补拉，
    # 故放行港股；北交所（bj.）保持剔除，保持与选股流程一致。
    n_plan = len(plan_failed) + len(plan_need_today)
    plan_failed = [
        t for t in plan_failed if _is_eligible_ticker(t) and _in_market_scope(t, scope)
    ]
    plan_need_today = [
        t for t in plan_need_today if _is_eligible_ticker(t) and _in_market_scope(t, scope)
    ]
    if skipped := n_plan - len(plan_failed) - len(plan_need_today):
        print(f"ℹ️  剔除 {skipped} 只 ETF/北交所（不在本脚本拉取范围）")

    if dry_run:
        print("\n🧪 DRY-RUN 模式：仅打印补拉清单，不写缓存、不拉取数据")
        print(f"   将补齐历史: {len(plan_failed) if plan_path else '待全库扫描'} 只")
        print(f"   将补今日增量: {len(plan_need_today) if plan_path else '待全库扫描'} 只")
        return

    factory = get_data_factory()

    # 加载已完成和失败进度（断点续传），使用日期隔离防止跨日数据污染
    today = get_today_date()
    completed_tickers: set[str] = _load_completed_tickers(date_str=today)
    failed_tickers_cache: set[str] = _load_failed_tickers(date_str=today)
    if completed_tickers:
        print(f"📍 检测到已完成进度：{len(completed_tickers)} 只股票已成功拉取，将跳过")
    if failed_tickers_cache:
        print(f"📍 检测到失败进度：{len(failed_tickers_cache)} 只股票曾拉取失败，将重试")

    # 若补拉计划显示数据已是最新，无需补拉历史数据
    if plan_is_up_to_date:
        print("ℹ️  补拉计划显示数据已是最新（is_up_to_date=true），跳过历史数据补拉")
        failed_tickers: list[str] = []
    else:
        # ── 第二步：补齐失败股票的历史数据 ─────────────────────
        print("=" * 60)
        print("📌 第二步：补齐失败股票的历史数据")
        print("=" * 60)
        failed_tickers = plan_failed if plan_path else get_failed_tickers()
    failed_before = len(failed_tickers)
    # ETF 不在本脚本拉取范围（由 etf_history_sync.py 统一拉取）；
    # 港股放行（用户要求补拉港股数据）；北交所保持剔除；--markets 再收窄市场范围。
    failed_tickers = [
        t for t in failed_tickers if _is_eligible_ticker(t) and _in_market_scope(t, scope)
    ]
    # 增量跳过：跳过已有足够历史数据的 ticker（避免中断重启后重复拉取）

    failed_tickers = [t for t in failed_tickers if not _has_sufficient_history(t)]
    # 断点续传：跳过已在进度文件中标记完成的 ticker
    failed_tickers = [t for t in failed_tickers if t not in completed_tickers]
    # 将之前标记失败的 ticker 加入重试列表（去重），并同剔除 ETF，放行港股，剔除北交所
    if plan_is_up_to_date:
        retry_failed: list[str] = []
    else:
        retry_failed = [
            t
            for t in failed_tickers_cache
            if t not in completed_tickers
            and t not in failed_tickers
            and _is_eligible_ticker(t)
            and _in_market_scope(t, scope)
        ]
    if retry_failed:
        failed_tickers.extend(retry_failed)
        print(f"ℹ️  加入 {len(retry_failed)} 只之前失败的股票进行重试")
    if failed_before > len(failed_tickers) - len(retry_failed):
        print(f"ℹ️  跳过 {failed_before - len(failed_tickers) + len(retry_failed)} 只已完成的股票")

    # P2-1: Step 1 全市场短路 - 如果没有需要处理的股票，直接跳过第二步
    if not failed_tickers:
        print("ℹ️  无需补拉的股票（全部已完成或因 ETF/北交所/市场范围被剔除），跳过历史数据补拉")
        # 继续进入今日增量步骤
        print("✅ 历史数据补拉完成")
        _flush_completed(completed_tickers, failed_tickers_cache, date_str=today)

    success_13 = 0
    failed_13 = []
    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        futures = {
            executor.submit(fetch_full_range, factory, t, get_provider_chain(t)): t
            for t in failed_tickers
        }
        for i, future in enumerate(as_completed(futures), 1):
            ticker = futures[future]
            try:
                provider, n_rows, detail = future.result(timeout=FETCH_TIMEOUT + 5)
                # 如果第一次失败，进行重试
                if provider in ("timeout", "failed"):
                    provider, n_rows, detail = _fetch_with_retry(
                        fetch_full_range,
                        factory,
                        ticker,
                        get_provider_chain(ticker),
                        max_retries,
                        retry_delay,
                    )
                if provider == "timeout":
                    failed_13.append((ticker, f"超时 {FETCH_TIMEOUT}s"))
                    _mark_failed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                    print(f"  ⏱️  {i}/{len(failed_tickers)} 超时: {ticker}")
                elif provider == "failed":
                    failed_13.append((ticker, detail))
                    _mark_failed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                    print(f"  ❌ {i}/{len(failed_tickers)} 失败: {ticker} ({detail[:60]})")
                else:
                    success_13 += 1
                    _mark_completed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                    print(
                        f"  ✅ {i}/{len(failed_tickers)} {ticker}: {provider} 拉取 {n_rows} 条 {detail}"
                    )
            except Exception as e:
                failed_13.append((ticker, str(e)))
                _mark_failed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                print(f"  ❌ {i}/{len(failed_tickers)} 异常: {ticker} ({e})")
    print(
        f"\n第二步结果: 成功 {success_13}/{len(failed_tickers)}, 失败 {len(failed_13)}/{len(failed_tickers)}"
    )
    if failed_13:
        print(f"   仍失败: {[t for t, _ in failed_13]}")
    print()
    _flush_completed(completed_tickers, failed_tickers_cache, date_str=today)

    # ── 第三步：检查哪些股票缺少今日数据 ───────────────────────
    print("=" * 60)
    print(f"📌 第三步：同步今日（{get_expected_date()}）增量数据")
    print("=" * 60)

    today = get_expected_date()
    # 若补拉计划显示数据已是最新（如非交易日/周末），无需网络拉取今日增量
    if plan_is_up_to_date:
        print("ℹ️  补拉计划显示数据已是最新（is_up_to_date=true），跳过今日增量网络拉取")
        need_today_from_db: list[str] = []
        plan_need_today = []
    else:
        # 动态查询数据库：找出所有缺少今日数据的股票（ETF/北交所由专属脚本处理）
        conn = get_sqlite_conn(CACHE_DB)
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT DISTINCT ticker FROM kline_cache
            WHERE ticker NOT IN (
                SELECT DISTINCT ticker FROM kline_cache
                WHERE end >= '{today}'
            )
            ORDER BY ticker
        """
        )
        need_today_from_db = [
            r[0]
            for r in cur.fetchall()
            if _is_eligible_ticker(r[0]) and _in_market_scope(r[0], scope)
        ]
        conn.close()

    # 合并计划中的 need_today 与数据库动态查询结果（取并集，避免计划缺失导致漏补）
    need_today_set = set(need_today_from_db)
    if plan_path:
        need_today_set.update(plan_need_today)

    # 按市场排序：A股（sh./sz.）优先，其次北交所，最后港股；
    # 批与批串行处理，因此「A股全部落库后才会开始拉港股」是有保证的。
    _market_order = {"a": 0, "bse": 1, "etf": 2, "hk": 3}

    def _market_sort_key(t: str) -> tuple[int, str]:
        return (_market_order.get(market_key(t), 9), t)

    need_today = sorted(need_today_set, key=_market_sort_key)

    # 增量跳过：跳过已有今日数据的 ticker（双重保险，SQL 查询已排除但保留兜底）
    need_today_before = len(need_today)

    need_today = [t for t in need_today if not _has_today_data(t, today)]
    # 今日数据每天都需要重新拉取，不应根据历史完成记录跳过；
    # 即使 ticker 在之前的历史同步中标记为完成，今日数据也可能缺失。
    if need_today_before > len(need_today):
        print(f"ℹ️  跳过 {need_today_before - len(need_today)} 只已有今日数据的股票")
    plan_src = (
        f"（来自补拉计划 {len(plan_need_today)} 只 + 数据库查询 {len(need_today_from_db)} 只，合并去重 {len(need_today)} 只）"
        if plan_path
        else "（含北交所，数据库查询）"
    )
    print(f"需要补今日数据的股票: {len(need_today)} 只 {plan_src}")
    print()

    # 分批同步今日增量
    success_today = 0
    failed_today = []
    batch_size = 50
    # 增量合并（默认）：仅追加最新 K 线到现有记录，不覆盖历史
    # no_incremental（全量覆盖）：重拉完整历史段，覆盖该 ticker 的 K 线记录
    for batch_start in range(0, len(need_today), batch_size):
        batch = need_today[batch_start : batch_start + batch_size]
        mode_label = "全量覆盖" if no_incremental else "增量合并"
        print(
            f"  批次 [{batch_start + 1}~{batch_start + len(batch)}/{len(need_today)}]（{mode_label}）"
        )
        with ThreadPoolExecutor(max_workers=WORKERS) as executor:
            if no_incremental:
                futures = {
                    executor.submit(fetch_full_range, factory, t, get_provider_chain(t)): t
                    for t in batch
                }
            else:
                futures = {
                    executor.submit(fetch_today_incremental, factory, t, get_provider_chain(t)): t
                    for t in batch
                }
            for future in as_completed(futures):
                ticker = futures[future]
                try:
                    provider, n_rows, detail = future.result(timeout=FETCH_TIMEOUT + 5)
                    # 如果第一次失败，进行重试
                    if provider in ("timeout", "failed"):
                        provider, n_rows, detail = _fetch_with_retry(
                            fetch_today_incremental,
                            factory,
                            ticker,
                            get_provider_chain(ticker),
                            max_retries,
                            retry_delay,
                        )
                    if provider in ("timeout", "failed"):
                        failed_today.append((ticker, detail))
                        _mark_failed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                    else:
                        success_today += 1
                        _mark_completed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
                except Exception as e:
                    failed_today.append((ticker, str(e)))
                    _mark_failed(ticker, completed_tickers, failed_tickers_cache, date_str=today)
            time.sleep(1)  # 短暂休息避免API限流

    print(
        f"\n第三步结果: 成功 {success_today}/{len(need_today)}, 失败 {len(failed_today)}/{len(need_today)}"
    )
    if failed_today:
        print(f"   仍失败: {[t for t, _ in failed_today]}")
    print()
    _flush_completed(completed_tickers, failed_tickers_cache, date_str=today)

    # ── 第四步：最终统计 ───────────────────────────────────────
    print("=" * 60)
    print("📌 第四步：最终数据统计")
    print("=" * 60)
    conn = get_sqlite_conn(CACHE_DB)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM kline_cache")
    total = cur.fetchone()[0]
    cur.execute("SELECT COUNT(DISTINCT ticker) FROM kline_cache")
    tickers = cur.fetchone()[0]
    cur.execute("SELECT MAX(end) FROM kline_cache")
    latest = cur.fetchone()[0]
    today = get_expected_date()
    cur.execute("SELECT COUNT(DISTINCT ticker) FROM kline_cache WHERE end >= ?", (today,))
    has_today = cur.fetchone()[0]
    cur.execute(
        """
        SELECT COUNT(DISTINCT ticker) FROM kline_cache
        WHERE start <= '2020-12-31' AND end >= '2020-01-01'
    """
    )
    has_2020 = cur.fetchone()[0]
    conn.close()

    print(f"  总记录数:   {total}")
    print(f"  股票数:     {tickers}")
    print(f"  最新日期:   {latest}")
    print(f"  今日数据:   {has_today}/{tickers} ({has_today * 100 / max(tickers, 1):.1f}%)")
    print(f"  2020年数据: {has_2020}/{tickers} ({has_2020 * 100 / max(tickers, 1):.1f}%)")
    print("=" * 60)
    print("✅ 全部完成")

    # ── 写入今日增量结果文件（供 flow_runner 判断是否启动后续选股步骤）─────
    sync_result_file = Path("outputs/results/daily_sync_result.json")
    sync_result_file.parent.mkdir(parents=True, exist_ok=True)
    sync_result = {
        "date": today,
        "today_increment_count": success_today,
        "total_processed": len(need_today),
        "success_count": success_today,
        "failed_count": len(failed_today),
        "total_db_records": total,
        "total_db_tickers": tickers,
        "has_today_data": has_today,
        "latest_date": latest,
    }
    sync_result_file.write_text(
        json.dumps(sync_result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info(f"💾 今日增量同步结果已写入: {sync_result_file}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。

    Args:
        argv: 参数列表，缺省取 ``sys.argv[1:]``。

    Returns:
        解析后的命名空间（plan / dry_run / no_incremental / no_backup /
        max_retries / retry_delay）。
    """
    parser = argparse.ArgumentParser(description="补齐失败股票历史数据 + 今日增量同步")
    parser.add_argument(
        "--plan",
        default=None,
        help="补拉计划 JSON 路径（由 scripts/check_data_status.py 生成）；缺省时全库扫描",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅打印补拉清单，不写缓存",
    )
    parser.add_argument(
        "--no-incremental",
        action="store_true",
        help="禁用增量合并，改为全量覆盖（重拉完整历史段）",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="跳过写入前的自动备份（默认会备份 pipeline_cache.db / metadata.json）",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="单只股票拉取失败后的最大重试次数（默认 3 次）",
    )
    parser.add_argument(
        "--retry-delay",
        type=float,
        default=10.0,
        help="单只股票重试前的等待间隔（秒，默认 10 秒）",
    )
    parser.add_argument(
        "--markets",
        type=_markets_arg,
        default=frozenset({"all"}),
        metavar="RANGE",
        help=(
            "拉取市场范围：all（默认，A股+港股）/ a（仅A股）/ hk（仅港股），"
            "可逗号组合如 a,hk；ETF 请用 scripts/etf_history_sync.py"
        ),
    )
    return parser.parse_args(argv)


def run_cli(argv: list[str] | None = None) -> None:
    """解析命令行参数并执行主流程。

    供 ``scripts/fill_missing_and_today.py`` 兼容层与 ``python -m`` 调用，
    避免命令行参数被静默丢弃。

    Args:
        argv: 参数列表，缺省取 ``sys.argv[1:]``。
    """
    args = parse_args(argv)
    main(
        plan_path=args.plan,
        dry_run=args.dry_run,
        no_incremental=args.no_incremental,
        backup=not args.no_backup,
        max_retries=args.max_retries,
        retry_delay=args.retry_delay,
        markets=args.markets,
    )


if __name__ == "__main__":
    run_cli()
