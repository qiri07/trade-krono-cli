"""scripts.sync_tdx_local — 检查本地通达信数据并导入转 QFQ（若可用）。

在每日流程 sync 步骤前运行，检查本地通达信 vipdoc 目录是否有最新数据：
- 读取若干样本 .day 文件的最新日期
- 若最新日期 >= 期望交易日（或前一交易日），说明本地数据是最新的
- 则调用 import_tdx_day.py 导入原始数据 + convert_tdx_to_qfq.py 转前复权
- 输出已处理的 ticker 列表到 JSON，供后续 sync 步骤跳过

若本地数据不可用或不够新，直接退出（exit 0），由后续 sync 步骤走联网数据源。

用法：
    uv run python scripts/sync_tdx_local.py                     # dry-run，只体检不写库
    uv run python scripts/sync_tdx_local.py --apply             # 实际导入并转换
    uv run python scripts/sync_tdx_local.py --apply --vipdoc-dir /path/to/vipdoc
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from loguru import logger

# 复用 import_tdx_day 的核心函数
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts._utils import expected_trading_day
from scripts.convert_tdx_to_qfq import convert_tdx_to_qfq
from scripts.import_tdx_day import discover_tickers, parse_day_file
from trade_krono_cli.logger import setup_logger

# 默认通达信 vipdoc 目录
_DEFAULT_VIPDOC_DIR = Path("/home/onai/.local/share/tdxcfv/drive_c/tc/vipdoc")
# 样本检查的股票数量（每市场随机抽取）
_SAMPLE_PER_MARKET = 5
# 结果输出文件
_OUTPUT_FILE = Path("outputs/results/tdx_sync_result.json")


def _get_tdx_latest_date(vipdoc_dir: Path, markets: list[str]) -> str | None:
    """抽样检查 TDX 数据的最新日期。

    从每个市场随机抽取 _SAMPLE_PER_MARKET 只股票，读取其 .day 文件最后一条记录的日期，
    取所有样本中的最大日期作为 TDX 整体最新日期。
    """
    latest_dates: list[str] = []
    for market in markets:
        tickers_files = discover_tickers(vipdoc_dir, market)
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


def _is_tdx_fresh(vipdoc_dir: Path, expected_date: str, tolerance_days: int = 1) -> tuple[bool, str | None]:
    """判断 TDX 数据是否足够新。

    Args:
        vipdoc_dir: 通达信 vipdoc 目录
        expected_date: 期望交易日（YYYY-MM-DD）
        tolerance_days: 容忍天数，TDX 数据最新日期 >= expected_date - tolerance_days 视为新鲜

    Returns:
        (是否新鲜, TDX最新日期字符串或None)
    """
    markets = ["sh", "sz", "bj"]
    latest = _get_tdx_latest_date(vipdoc_dir, markets)
    if latest is None:
        return False, None
    try:
        latest_dt = datetime.strptime(latest, "%Y-%m-%d").date()
        expected_dt = datetime.strptime(expected_date, "%Y-%m-%d").date()
        min_acceptable = expected_dt - timedelta(days=tolerance_days)
        return latest_dt >= min_acceptable, latest
    except ValueError:
        return False, latest


def _import_tdx_and_convert(
    vipdoc_dir: Path,
    apply: bool,
    markets: list[str],
    tickers: list[str] | None = None,
) -> dict[str, int]:
    """导入 TDX 原始数据并转 QFQ，返回统计。"""
    if not apply:
        logger.info("[dry-run] 模拟导入 TDX 数据并转 QFQ")
        # dry-run: 统计会有多少 ticker
        total = 0
        for m in markets:
            found = discover_tickers(vipdoc_dir, m)
            if tickers:
                found = [(t, p) for t, p in found if t in tickers]
            total += len(found)
        return {"imported": total, "converted": total, "skipped": 0, "failed": 0}

    # 1. 导入原始数据
    from scripts.import_tdx_day import import_tdx_day

    raw_stats = import_tdx_day(
        vipdoc_dir=vipdoc_dir,
        market="a" if len(markets) == 3 else markets[0],
        apply=True,
        tickers=tickers,
    )
    logger.info(f"TDX 原始导入: {raw_stats}")

    # 2. 转前复权
    qfq_stats = convert_tdx_to_qfq(
        apply=True,
        market="a" if len(markets) == 3 else markets[0],
        tickers=tickers,
        mode="overwrite",  # 确保用本地数据覆盖
    )
    logger.info(f"TDX 前复权转换: {qfq_stats}")

    return {
        "imported": raw_stats["imported"],
        "converted": qfq_stats["imported"],
        "skipped": raw_stats["skipped"] + qfq_stats["skipped"],
        "failed": raw_stats["failed"] + qfq_stats["failed"],
    }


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
    """获取 TDX 本地有数据的 ticker 列表（用于更新 sync plan）。"""
    handled: list[str] = []
    for m in markets:
        found = discover_tickers(vipdoc_dir, m)
        if tickers:
            found = [(t, p) for t, p in found if t in tickers]
        handled.extend([t for t, _ in found])
    return handled


def sync_tdx_local(
    vipdoc_dir: Path = _DEFAULT_VIPDOC_DIR,
    apply: bool = False,
    tolerance_days: int = 1,
    markets: list[str] | None = None,
    tickers: list[str] | None = None,
) -> int:
    """主流程入口。返回 exit code（0=成功/跳过，非0=失败）。"""
    setup_logger()

    expected = expected_trading_day()
    logger.info(f"期望交易日: {expected}")

    # 1. 检查 vipdoc 目录
    if not vipdoc_dir.exists():
        logger.info(f"TDX vipdoc 目录不存在: {vipdoc_dir}，跳过本地同步，走联网数据源")
        return 0

    # 2. 检查数据新鲜度
    target_markets = markets or ["sh", "sz", "bj"]
    is_fresh, latest = _is_tdx_fresh(vipdoc_dir, expected, tolerance_days)
    if not is_fresh:
        logger.info(f"TDX 数据不够新（最新: {latest}，期望: {expected}），跳过本地同步，走联网数据源")
        return 0

    logger.info(f"✅ TDX 数据新鲜（最新: {latest} >= {expected} - {tolerance_days}天），开始本地导入+转换")

    # 3. 导入并转换
    stats = _import_tdx_and_convert(vipdoc_dir, apply, target_markets, tickers)

    # 4. 获取已处理的 ticker 并更新 sync plan
    handled = _get_tdx_handled_tickers(vipdoc_dir, target_markets, tickers)
    if apply and handled:
        _update_sync_plan(handled)

    # 5. 输出结果 JSON
    result = {
        "status": "success" if stats["failed"] == 0 else "partial",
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
    args = parser.parse_args()

    target_markets = ["sh", "sz", "bj"] if args.market == "a" else [args.market]
    only = [t.strip() for t in args.tickers.split(",") if t.strip()] or None

    return sync_tdx_local(
        vipdoc_dir=Path(args.vipdoc_dir),
        apply=args.apply,
        tolerance_days=args.tolerance_days,
        markets=target_markets,
        tickers=only,
    )


if __name__ == "__main__":
    sys.exit(main())
