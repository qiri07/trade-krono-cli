#!/usr/bin/env python3
"""盘中/盘后参考数据与财务数据统一预拉取。

融合 intraday_ref_financial.py 与 unified_data_pull.py 的优点：

流程（两段，均幂等、缓存优先）：
  1. 参考数据（fetch_reference_data.py）：名称、PE/PB、行业、上市日期、分红等；
     按 24h TTL 增量刷新，缓存未过期则跳过；--force-refresh 强制全量；
     走 fetch_reference_data checkpoint，缺失/失败项自动续传。
  2. 财务数据（prewarm_financial_cache.py）：财报段（ROE/扣非/现金流/负债率/
     分红/行业/股东户数），与股价无关，盘中可安全拉取；估值段（PE/PB/
     PCF/PS 及近 5 年分位）依赖收盘价，盘中默认不拉，盘后用
     --mode post_market 或 --mode full 单独补全。

缓存与断点续传：
  - 参数数据段：refresh_metadata_if_stale 24h TTL 增量，缓存新鲜则整段跳过。
  - 财务数据段：JSON 状态文件 data_pull_state_<日期>_<模式>.json 段级记录完成
    情况，--resume 跳过已完成段；prewarm/backfill_valuation 内部 TTL 90 天，
    命中即跳过，失败项下次自动重试。
  - 每段结束后调用 backup_all 做差异备份（源文件未变化则跳过拷贝）。
  - 每段结束均打印成功/总条数，失败不阻断主流程，供 flow_runner 断点续传。

模式：
  intraday   参数数据 + 财务财报段（盘中，不依赖收盘价）
  post_market 参数数据 + 财务估值段（盘后，依赖收盘价）
  full       先执行 intraday，再执行 post_market

用法：
  # 盘中：拉参考数据（TTL 增量）+ 财务报表段
  uv run python scripts/intraday_ref_financial.py
  # 盘中仅拉指定股票，限前 100 只试跑
  uv run python scripts/intraday_ref_financial.py --tickers "sh.600519,sz.000858" --limit 100
  # 强制全量刷新参数数据（忽略 24h TTL）
  uv run python scripts/intraday_ref_financial.py --force-refresh
  # 盘后补估值段（仅对已有财报段条目补 PE/PB 等）
  uv run python scripts/intraday_ref_financial.py --mode post_market
  # 全量：盘中 + 盘后，启用断点续传
  uv run python scripts/intraday_ref_financial.py --mode full --resume
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import expected_trading_day  # noqa: E402
from scripts._utils.metadata import load_metadata_index  # noqa: E402
from scripts.backup_cache import backup_all  # noqa: E402
from scripts.fetch_reference_data import (  # noqa: E402
    main as fetch_metadata_main,
)
from scripts.fetch_reference_data import (  # noqa: E402
    refresh_metadata_if_stale,
)
from scripts.prewarm_financial_cache import backfill_valuation, prewarm  # noqa: E402

# 同一 akshare 接口最大并发 2（见 AGENTS.md 并发约定与 _financial_workers）
DEFAULT_FINANCIAL_WORKERS = 2
# 参数数据刷新阈值（小时），与 check_data_status / metadata step 一致
METADATA_TTL_HOURS = 24.0
# 断点续传状态文件目录
STATE_DIR = Path("outputs/cache")


def _state_path(date_str: str, mode: str) -> Path:
    """返回断点续传状态文件路径。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / f"data_pull_state_{date_str}_{mode}.json"


def _load_state(date_str: str, mode: str) -> dict[str, object]:
    """加载状态文件，缺失或损坏时返回空字典。"""
    path = _state_path(date_str, mode)
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


def _save_state(date_str: str, mode: str, state: dict[str, object]) -> None:
    """原子写入状态文件。"""
    path = _state_path(date_str, mode)
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _segment_done(state: dict[str, object], segment: str) -> bool:
    """判断指定段是否已标记完成。"""
    segments = state.get("segments", {})
    if not isinstance(segments, dict):
        return False
    seg = segments.get(segment, {})
    if not isinstance(seg, dict):
        return False
    return bool(seg.get("done"))


def _mark_segment_done(state: dict[str, object], segment: str) -> None:
    """将指定段标记为完成并持久化。"""
    segments_val = state.get("segments")
    segments: dict[str, object]
    if isinstance(segments_val, dict):
        segments = segments_val
    else:
        segments = {}
        state["segments"] = segments
    segments[segment] = {
        "done": True,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _resolve_tickers(
    tickers_input: list[str] | None,
    limit: int,
) -> list[str]:
    """解析待处理 ticker 列表。

    优先使用 --tickers 指定的列表；否则从 metadata.json 读取全部 A 股
    带前缀键（sh./sz.）。limit > 0 时仅取前 N 只，供试跑使用。
    """
    if tickers_input is not None:
        tickers = list(tickers_input)
    else:
        meta = load_metadata_index(
            include_bare_keys=False,
            include_non_astock=False,
        )
        tickers = sorted(k for k in meta if k.startswith(("sh.", "sz.")))
    if limit > 0:
        tickers = tickers[:limit]
    return tickers


def _run_metadata(force_refresh: bool) -> None:
    """拉取/刷新参数数据（按 TTL 增量，或强制全量）。"""
    logger.info("[1/3] 参数数据：名称、PE/PB、行业、上市日期、分红等")
    try:
        if force_refresh:
            fetch_metadata_main(tickers_input=None, resume=False, use_checkpoint=True)
        else:
            refreshed = refresh_metadata_if_stale(max_age_hours=METADATA_TTL_HOURS)
            if not refreshed:
                logger.info("参数数据缓存新鲜（<24h），本段跳过")
        logger.info("[1/3] 参数数据段完成")
    except Exception as exc:  # 下游选步兜底现场抓取，此处记录后向上透传
        logger.error(f"参数数据拉取异常（下游将兜底现场抓取）: {exc}")
        raise


def _run_financial(
    tickers: list[str],
    date_str: str,
    workers: int,
    valuation_only: bool,
    include_valuation: bool,
    state: dict[str, object],
) -> None:
    """拉取财务缓存：盘中默认只写财报段；盘后补估值段。

    Raises:
        Exception: 财务预热/估值补全的顶层异常，由 main 向上透传。
    """
    if valuation_only:
        if _segment_done(state, "valuation"):
            logger.info("[2/3] 估值段已完成，跳过")
            return
        logger.info("[2/3] 补齐估值段（PE/PB/PCF/PS + 近 5 年分位，盘后）")
        try:
            ok, total = backfill_valuation(tickers, date_str, workers)
            logger.info(f"[2/3] 估值段补全完成：{ok}/{total} 只")
            _mark_segment_done(state, "valuation")
        except Exception as exc:
            logger.error(f"估值段补全异常: {exc}")
            raise
        return

    if _segment_done(state, "financial"):
        logger.info("[2/3] 财务段已完成，跳过")
        return

    logger.info(
        "[2/3] 预热财务缓存（财报段，盘中可拉，不依赖收盘价）"
        + ("（含估值段）" if include_valuation else "（估值段已跳过）")
    )
    try:
        ok, total = prewarm(
            tickers,
            date_str,
            workers,
            include_valuation=include_valuation,
        )
        logger.info(f"[2/3] 财务缓存预热完成：{ok}/{total} 只写入 financial_cache")
        _mark_segment_done(state, "financial")
    except Exception as exc:
        logger.error(f"财务缓存预热异常: {exc}")
        raise


def main(
    tickers_input: list[str] | None = None,
    date_str: str | None = None,
    workers: int = DEFAULT_FINANCIAL_WORKERS,
    force_refresh: bool = False,
    valuation_only: bool = False,
    include_valuation: bool = False,
    limit: int = 0,
    mode: str = "intraday",
    resume: bool = False,
) -> None:
    """执行盘中/盘后参数 + 财务数据预拉取。

    Args:
        tickers_input: 指定 ticker 列表（None=全量 A 股）。
        date_str: 分析日期 YYYY-MM-DD（None=最近交易日）。
        workers: 财务抓取并发度（同一 akshare 接口最大并发 2，建议不超过 2）。
        force_refresh: 忽略参数数据 TTL，强制全量刷新。
        valuation_only: [已废弃] 等价于 --mode post_market，仅补估值段。
        include_valuation: 盘中模式下也一并拉取估值段（不推荐，盘中估值为 stale）。
        limit: 仅处理前 N 只（0=全量，试跑用）。
        mode: 运行模式，intraday/post_market/full。
        resume: 启用断点续传，跳过已完成段。
    """
    date_str = date_str or expected_trading_day()
    state = _load_state(date_str, mode) if resume else {}
    state.setdefault("date", date_str)
    state.setdefault("mode", mode)
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")

    mode_label = {
        "intraday": "盘中预拉取",
        "post_market": "盘后估值补全",
        "full": "全量（盘中 + 盘后）",
    }.get(mode, mode)
    logger.info(
        f"{mode_label}：日期={date_str}, workers={workers}, "
        f"tickers={'指定' if tickers_input else '全量A股'}"
    )

    _run_metadata(force_refresh=force_refresh)
    _save_state(date_str, mode, state)

    tickers = _resolve_tickers(tickers_input, limit)

    if mode in ("intraday", "full"):
        _run_financial(
            tickers=tickers,
            date_str=date_str,
            workers=workers,
            valuation_only=False,
            include_valuation=include_valuation,
            state=state,
        )
        _save_state(date_str, mode, state)
        backup_all(keep=10)

    if mode in ("post_market", "full"):
        _run_financial(
            tickers=tickers,
            date_str=date_str,
            workers=workers,
            valuation_only=True,
            include_valuation=False,
            state=state,
        )
        _save_state(date_str, mode, state)
        backup_all(keep=10)

    logger.info("参数/财务数据预拉取全部完成")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="盘中/盘后参数与财务数据统一预拉取（缓存优先，幂等可重跑）"
    )
    parser.add_argument(
        "--tickers",
        default=None,
        help="逗号分隔 ticker（带前缀，如 sh.600519），空=全量 A 股",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_FINANCIAL_WORKERS,
        help=f"财务抓取并发度（同一 akshare 接口最大并发 2，默认 {DEFAULT_FINANCIAL_WORKERS}）",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="忽略 24h TTL，强制全量刷新参数数据",
    )
    parser.add_argument(
        "--valuation-only",
        action="store_true",
        help="[已废弃] 等价于 --mode post_market，仅补估值段",
    )
    parser.add_argument(
        "--include-valuation",
        action="store_true",
        help="盘中模式下也一并拉取估值段（不推荐，盘中估值为 stale）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="仅处理前 N 只（0=全量，试跑用）",
    )
    parser.add_argument(
        "--mode",
        choices=["intraday", "post_market", "full"],
        default="intraday",
        help="运行模式：intraday=盘中（参数数据+财务财报段）；"
        "post_market=盘后（估值段）；full=全量（盘中+盘后）",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="启用断点续传，跳过已完成段",
    )
    args = parser.parse_args()

    tickers = (
        [t.strip() for t in args.tickers.split(",") if t.strip()]
        if args.tickers
        else None
    )

    mode = args.mode
    if args.valuation_only:
        mode = "post_market"

    main(
        tickers_input=tickers,
        date_str=args.date,
        workers=args.workers,
        force_refresh=args.force_refresh,
        valuation_only=args.valuation_only,
        include_valuation=args.include_valuation,
        limit=args.limit,
        mode=mode,
        resume=args.resume,
    )
