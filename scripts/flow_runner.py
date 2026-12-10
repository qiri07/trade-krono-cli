#!/usr/bin/env python3
"""统一 step 注册表 + 基于 depends_on 的拓扑分层并行执行器。

设计目标：
  · 每个步骤注册为 dataclass，统一调度
  · `run --step X` 单独执行；`run --all` 按 depends_on 拓扑分层并行执行
    （同层互不依赖，可并行；层间串行）
  · `--enable/--disable` 临时开关；`--dry-run` 只打印
  · 兼容旧 `daily_flow.sh` 的 env flag（NO_PUSH/NO_SYNC/SKIP_ETF/EXPORT）

用法：
  uv run python scripts/flow_runner.py list
  uv run python scripts/flow_runner.py run --step check
  uv run python scripts/flow_runner.py run --step sync
  uv run python scripts/flow_runner.py run --all
  uv run python scripts/flow_runner.py run --all --enable export
  uv run python scripts/flow_runner.py run --all --disable intraday
  uv run python scripts/flow_runner.py run --all --disable backup   # 关闭统一备份（下游各自备份）
  uv run python scripts/flow_runner.py run --all --dry-run
  uv run python scripts/flow_runner.py run --all --market a          # 仅 A 股（过滤港股/ETF step）
  uv run python scripts/flow_runner.py run --all --market hk         # 仅港股（含通用 step）

备份策略：`--all` 时由首个 `backup` step 统一做一次前置备份，`sync` / `sync_etf`
会自动追加 `--no-backup`，避免一轮流程重复拷贝 ~1.1 GB 的 pipeline_cache.db；
单独执行 `--step sync` 或 `--disable backup` 时，各 step 仍会自行备份。

并发与限流说明：
  · `sync`（K 线增量补拉）会写入 pipeline_cache.db，与 `sync_etf`、`whitelist`
    的缓存写入可能并发冲突。kline.py 的 set_kline 已通过 fcntl 文件锁
    实现跨进程写入串行化（见 trade_krono_cli/cache/kline.py sqlite_write_lock）。
  · Nemotron AI API 调用（buffett/whitelist/combined）跨进程共享限流器，
    见 trade_krono_cli/llm_rate_limiter.py wait_for_rate_limit_cross_process()。
  · 同一层内并发数由 max_workers 控制（默认 8），DB 写入密集型 step 建议
    单独或低并发执行。
"""

from __future__ import annotations

import argparse
import os
import signal  # noqa: F401  # 供测试 monkeypatch fr.signal（如 fr.signal.SIGKILL）
import subprocess  # noqa: F401  # 供测试 monkeypatch fr.subprocess.Popen
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts._utils import expected_trading_day  # noqa: E402
from scripts._utils.flow_runner import (  # noqa: E402
    _get_today_kline_count,
    _topo_layers,
)
from scripts._utils.flow_runner import (  # noqa: E402
    _suppress_auto_backup as _suppress_auto_backup_impl,
)
from scripts._utils.flow_runner import (  # noqa: E402
    all_step_names as _all_step_names,
)
from scripts._utils.flow_runner import (  # noqa: E402
    load_checkpoint as _load_checkpoint,
)
from scripts._utils.flow_runner import (  # noqa: E402
    resolve_enabled_steps as _resolve_enabled_steps,
)
from scripts._utils.flow_runner import (  # noqa: E402
    run_step as _run_step,
)
from scripts._utils.flow_runner import (  # noqa: E402
    save_checkpoint as _save_checkpoint,
)
from scripts.flow_steps import (  # noqa: E402
    BACKUP_STEP_NAME,
    DRY_RUN,  # noqa: F401  # 供测试 monkeypatch fr.DRY_RUN
    MIN_TODAY_KLINE_COUNT,
    STEPS,
    Step,
    get_step,
)
from scripts.universe_filter import universe_path  # noqa: E402

# 由 backup step 统一备份后，这些自带备份的 step 追加 --no-backup，保证一轮流程只备一次


def checkpoint_path() -> Path:
    """返回当天 flow checkpoint 文件路径（results 目录，与测试隔离保持一致）。"""
    results_dir = Path(
        os.getenv("TRADING_KRONO_RESULTS_DIR", str(PROJECT_ROOT / "outputs" / "results"))
    )
    return results_dir / f"flow_checkpoint_{expected_trading_day()}.json"


def load_checkpoint() -> dict[str, str]:
    """加载当天已记录的 step 执行状态（缺失或损坏时返回空字典）。"""
    return _load_checkpoint(checkpoint_path())


def save_checkpoint(statuses: dict[str, str]) -> None:
    """保存当天 step 执行状态 checkpoint（断点记录）。"""
    _save_checkpoint(statuses, checkpoint_path())


def run_step(step: Step, dry_run: bool = False) -> int:
    """执行单个 step；返回 exit code（dry_run 时返回 0）。"""
    return _run_step(step, dry_run=dry_run)


def resolve_enabled_steps(
    enable: list[str] | None = None,
    disable: list[str] | None = None,
    market: str = "all",
) -> list[Step]:
    """根据 --enable/--disable/--market 计算最终要执行的 step 列表。"""
    return _resolve_enabled_steps(enable=enable, disable=disable, market=market)


def _suppress_auto_backup(step: Step) -> Step:
    """给自带备份的 step 追加 `--no-backup`（本轮已由 backup step 统一备份）。"""
    return _suppress_auto_backup_impl(step)


def all_step_names() -> list[str]:
    return _all_step_names()


def cmd_list() -> int:
    """打印全部 step（含默认启用状态）。"""
    print(f"{'step':<12} {'default':<10} {'description'}")
    print("-" * 70)
    for s in STEPS:
        default = "enabled" if s.enabled_by_default else "DISABLED"
        print(f"{s.name:<12} {default:<10} {s.description}")
    print()
    print(
        f"共 {len(STEPS)} 个 step；`run --all` 默认执行 {sum(1 for s in STEPS if s.enabled_by_default)} 个"
    )
    return 0


def _print_duration_summary(
    targets: list[Step],
    statuses: dict[str, str],
    durations: dict[str, float],
    t0: float,
) -> None:
    """打印本轮各步执行状态与耗时，以及总耗时。"""
    total_s = round(time.perf_counter() - t0, 2)
    print("\n⏱ 步骤耗时汇总（本轮）:")
    print(f"  {'step':<14} {'status':<10} {'耗时(s)'}")
    for s in targets:
        status = statuses.get(s.name, "—")
        print(f"  {s.name:<14} {status:<10} {durations.get(s.name, 0.0):.2f}s")
    print(f"  总耗时: {total_s}s")


def cmd_run(
    step: str | None = None,
    all_steps: bool = False,
    enable: list[str] | None = None,
    disable: list[str] | None = None,
    dry_run: bool = False,
    strict: bool = False,
    resume: bool = False,
    force: bool = False,
    market: str = "all",
) -> int:
    """run 子命令：单步或全量拓扑分层并行。

    断点续传（resume）语义：
      - 默认（resume=False）：执行所有启用 step，按 depends_on 拓扑分层并行；
        前置依赖失败时跳过下游 step，避免用脏数据推导后续结论；
        单个 step 失败继续执行其余独立 step
      - resume=True：跳过当天 checkpoint 中标记为 success 的 step，从首个未成功
        的 step 开始执行；任一 step 失败时立即停止（断点），等待下次 resume 重试

    备份语义：backup step 在本次执行计划内（或当天已成功）时，sync / sync_etf
    自动追加 `--no-backup`，保证一轮流程只做一次前置备份。
    """
    if all_steps:
        targets = resolve_enabled_steps(enable=enable, disable=disable, market=market)
        if not targets:
            print("没有可执行的 step（全部被禁用？）")
            return 1
        # 本轮启用 step 的 name 集合，用于过滤 checkpoint 中不属于本轮的残留状态
        enabled_names: set[str] = {s.name for s in targets}
        statuses: dict[str, str] = {}
        # 跨轮脏读修复：非 resume 模式下，清掉 checkpoint 里不属于本轮 targets 的 step
        # 状态（例如上一轮启用了 sync_hk 本轮 --disable 了它，残留的 failed 会误导）。
        if not resume:
            legacy = load_checkpoint()
            for name in enabled_names:
                if name in legacy:
                    statuses[name] = legacy[name]
            # 丢弃本轮未启用的 step 残留
            stale = [n for n in legacy if n not in enabled_names]
            if stale:
                print(f"  🧹 已清除 checkpoint 中本轮未启用的 step 残留: {sorted(stale)}")
        # 本轮是否已有统一备份：backup step 在本次执行计划内，或当天 checkpoint 已记录成功
        backup_done = any(s.name == BACKUP_STEP_NAME for s in targets)
        if resume:
            # resume 保留 checkpoint 全部累积状态（含未启用的 step），
            # 用于 backup 成功判断与断点跳过；不做残留清理。
            statuses = load_checkpoint()
            backup_done = backup_done or statuses.get(BACKUP_STEP_NAME) == "success"
            pending_names = {s.name for s in targets if statuses.get(s.name) != "success"}
            if not pending_names:
                print("✅ 断点续传：当天所有启用 step 均已成功，无待执行 step")
                return 0
            targets = [s for s in targets if s.name in pending_names]
        if backup_done:
            # 一轮流程只保留一份前置备份：下游自带备份的 step 不再各自备份
            targets = [_suppress_auto_backup(s) for s in targets]
        print(f"▶ 分层并行执行 {len(targets)} 个 step")
        t_run_all = time.perf_counter()
        durations: dict[str, float] = {}
        # 基于 depends_on 拓扑分层：同层互不依赖，可并行；层间串行
        layers = _topo_layers(targets)
        for i, layer in enumerate(layers, 1):
            layer_names = [s.name for s in layer]
            print(f"  第 {i} 层: {layer_names}")

        failed_set: set[str] = set()
        skipped_set: set[str] = set()
        first_failure_rc: int | None = None
        # 今日数据量门控：仅在首次遇到选择层前检查一次，避免重复判定
        selection_gate_checked = False
        selection_gate_blocked = False
        SELECTION_STEP_NAMES = frozenset(
            {
                "buffett",
                "resonance",
                "multi_head",
                "whitelist",
                "double_ma",
                "macd_ma",
                "czsc",
                "intraday",
                "sixdim",
                "combined",
            }
        )
        for layer_idx, layer in enumerate(layers, 1):
            # 检查今日数据量门控（仅在首次遇到选择层前检查一次，避免每层重复判定）
            has_selection = any(s.name in SELECTION_STEP_NAMES for s in layer)
            if has_selection and not selection_gate_checked:
                selection_gate_checked = True
                today_count = _get_today_kline_count()
                if today_count < MIN_TODAY_KLINE_COUNT and not force:
                    print(
                        f"  ⚠️  今日数据量 {today_count} < {MIN_TODAY_KLINE_COUNT} 条，跳过选股步骤（--force 强制执行）"
                    )
                    selection_gate_blocked = True

            if selection_gate_blocked:
                # 跳过本层的所有选择步骤，不污染 failed_set
                selection_in_layer = [s for s in layer if s.name in SELECTION_STEP_NAMES]
                for s in selection_in_layer:
                    print(
                        f"  ⏭️  跳过 [{s.name}]：今日数据量不足，未达到 {MIN_TODAY_KLINE_COUNT} 条"
                    )
                    statuses[s.name] = "skipped"
                    skipped_set.add(s.name)
                    durations[s.name] = 0.0
                runnable = [s for s in layer if s.name not in SELECTION_STEP_NAMES]
                if not runnable:
                    if not dry_run:
                        save_checkpoint(statuses)
                    continue
            else:
                # 过滤掉依赖已失败、已跳过或已--disable step 的 step（避免基于缺失/脏数据推导后续结论）。
                # resume 模式下，若依赖已在 checkpoint 中标记 success，视为可用。
                step_names = {s.name for s in STEPS}
                runnable = [
                    s
                    for s in layer
                    if not any(
                        d in failed_set
                        or d in skipped_set
                        or (
                            d in step_names
                            and d not in enabled_names
                            and statuses.get(d) != "success"
                        )
                        for d in s.depends_on
                    )
                ]
                skipped_in_layer = [s for s in layer if s not in runnable]
                for s in skipped_in_layer:
                    blocked = sorted(
                        d
                        for d in s.depends_on
                        if d in failed_set
                        or d in skipped_set
                        or (d in step_names and d not in enabled_names and statuses.get(d) != "success")
                    )
                    print(f"  ⏭️  跳过 [{s.name}]：前置 step 不可用（{blocked}）")
                    statuses[s.name] = "skipped"
                    skipped_set.add(s.name)
                    durations[s.name] = 0.0
                if not runnable:
                    if not dry_run:
                        save_checkpoint(statuses)
                    continue

            print(
                f"\n▶ 第 {layer_idx} 层并行执行 {len(runnable)} 个 step: "
                f"{[s.name for s in runnable]}"
            )
            layer_results: dict[str, int] = {}
            max_workers = min(len(runnable), 8)
            t0s = {s.name: time.perf_counter() for s in runnable}
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(run_step, s, dry_run=dry_run): s for s in runnable
                }
                for future in as_completed(futures):
                    s = futures[future]
                    rc = future.result()
                    layer_results[s.name] = rc
                    durations[s.name] = round(time.perf_counter() - t0s[s.name], 3)
                    statuses[s.name] = "success" if rc == 0 else "failed"
                    if rc != 0:
                        failed_set.add(s.name)
                        if first_failure_rc is None:
                            first_failure_rc = rc
            if not dry_run:
                save_checkpoint(statuses)

            # 打印本层结果
            for s in runnable:
                rc = layer_results[s.name]
                print(f"  {'✅' if rc == 0 else '❌'} [{s.name}] exit {rc}")

            # L3 `universe` 产出当日股票池快照后，将快照路径写入环境变量，
            # 供本轮后续选股 step 直接消费（不再各自调用 apply_universe_filter）。
            if "universe" in layer_results and layer_results["universe"] == 0:
                os.environ["TRADING_KRONO_UNIVERSE_FILE"] = str(
                    universe_path(expected_trading_day())
                )

            # strict 模式：首错即停，不执行后续层
            if strict and failed_set:
                _print_duration_summary(targets, statuses, durations, t_run_all)
                print(
                    f"  ✋ 严格模式：首个失败于 [{sorted(failed_set)[0]}]，停止后续层"
                )
                return first_failure_rc or 1

        _print_duration_summary(targets, statuses, durations, t_run_all)
        if failed_set:
            print(f"\n❌ 失败 step: {sorted(failed_set)}")
            return 1
        print(f"\n✅ 全部 {len(targets)} 个 step 执行完成")
        return 0
    if not step:
        print("请指定 --step <name> 或 --all")
        return 2

    single: Step | None = get_step(step)
    if single is None:
        print(f"未知 step: {step}（可用: {all_step_names()}）")
        return 2
    rc = run_step(single, dry_run=dry_run)
    if not dry_run:
        # 单步执行只覆盖当前 step 状态，保留当天已累积的其他 step 记录。
        # 跨轮脏读修复：单步 checkpoint 无法知道"本轮启用集合"，但可确保
        # 当前 step 本身的状态被更新；其他 step 状态沿用（属于合理累积）。
        statuses = load_checkpoint()
        if rc == 0:
            statuses[step] = "success"
            # 单步成功时，清除其下游依赖步骤的陈旧失败状态（允许重跑）：
            # 若之前某下游步骤因此步骤失败而标记为 failed，现此步骤已成功，
            # 下游步骤应有机会在下次 --all 或 --step 中重新执行。
            dependents = [s.name for s in STEPS if step in s.depends_on]
            for dep_name in dependents:
                if statuses.get(dep_name) == "failed":
                    del statuses[dep_name]
                    print(
                        f"  🧹 已清除下游依赖 [{dep_name}] 的陈旧失败状态（前置步骤 {step} 已成功）"
                    )
        else:
            statuses[step] = "failed"
        save_checkpoint(statuses)
    return rc


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="统一 step 注册表执行器")
    sub = parser.add_subparsers(dest="cmd")

    p_list = sub.add_parser("list", help="列出全部 step")

    def _list(_args: argparse.Namespace) -> int:
        return cmd_list()

    p_list.set_defaults(func=_list)

    p_run = sub.add_parser("run", help="执行 step（单步或全量串行）")
    p_run.add_argument("--step", default=None, help="执行单个 step（name）")
    p_run.add_argument("--all", action="store_true", help="串行执行全部默认开启 step")
    p_run.add_argument(
        "--enable",
        action="append",
        default=[],
        help="强制启用默认关闭 step（可重复或逗号分隔，两种写法均可）",
    )
    p_run.add_argument(
        "--disable",
        action="append",
        default=[],
        help="强制排除 step（可重复或逗号分隔，两种写法均可）",
    )
    p_run.add_argument("--dry-run", action="store_true", help="只打印命令不执行")
    p_run.add_argument(
        "--strict",
        action="store_true",
        help="首错即停（--all 时生效）",
    )
    p_run.add_argument(
        "--resume",
        action="store_true",
        help="断点续传：跳过当天已成功 step，从失败/未执行处继续",
    )
    p_run.add_argument(
        "--force",
        action="store_true",
        help="强制执行所有步骤（即使今日增量数据 < 5000 也执行选股步骤）",
    )
    p_run.add_argument(
        "--market",
        choices=["a", "hk", "all"],
        default="all",
        help=(
            "市场过滤：a=仅 A 股（过滤港股/ETF step，「今日流程」默认口径）；"
            "hk=仅港股；all=全部（默认）"
        ),
    )

    def _run(args: argparse.Namespace) -> int:
        # --enable/--disable 支持重复传参（append），也支持逗号分隔；统一摊平。
        enable_list = [x for v in args.enable for x in v.split(",") if x]
        disable_list = [x for v in args.disable for x in v.split(",") if x]
        return cmd_run(
            step=args.step,
            all_steps=args.all,
            enable=enable_list,
            disable=disable_list,
            dry_run=args.dry_run,
            strict=args.strict,
            resume=args.resume,
            force=args.force,
            market=args.market,
        )

    p_run.set_defaults(func=_run)
    return parser


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
