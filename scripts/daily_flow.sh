#!/usr/bin/env bash
# daily_flow.sh — 一键执行每日投研流程（薄壳，实际调度在 scripts/flow_runner.py）
#
# 用法（与历史保持兼容，env flag 透传给 flow_runner）：
#   bash scripts/daily_flow.sh                 # 默认：仅 A 股 step（「今日流程」口径，港股/ETF 已过滤）
#   MARKET=all bash scripts/daily_flow.sh      # 全市场（含港股/ETF step）
#   DRY_RUN=1 bash scripts/daily_flow.sh       # 只打印不执行
#   NO_PUSH=1 bash scripts/daily_flow.sh        # 跳过飞书推送（PUSH_FLAG=0）
#   NO_SYNC=1 bash scripts/daily_flow.sh        # 跳过数据同步类 step
#   SKIP_ETF=1 bash scripts/daily_flow.sh       # 跳过 ETF 同步
#   SKIP_HK=1 bash scripts/daily_flow.sh        # 跳过港股同步/元数据/筛选
#   EXPORT=1 bash scripts/daily_flow.sh         # 额外执行共享数据导出
#   RESUME=1 bash scripts/daily_flow.sh        # 断点续传：跳过已成功 step，从失败处继续
#   FORCE=1 bash scripts/daily_flow.sh         # 强制执行所有步骤（即使今日增量数据 < 5000 也执行选股）
#
# 单独执行某个 step：
#   uv run python scripts/flow_runner.py run --step check
#   uv run python scripts/flow_runner.py run --step sync
#   uv run python scripts/flow_runner.py run --all --enable export

set -uo pipefail
cd "$(dirname "$0")/.."

# 透传 env flag（flow_runner.py 在 import 时读取这些变量）
export DRY_RUN="${DRY_RUN:-0}"
export NO_PUSH="${NO_PUSH:-0}"
export NO_SYNC="${NO_SYNC:-0}"
export SKIP_ETF="${SKIP_ETF:-0}"
export SKIP_HK="${SKIP_HK:-0}"
export EXPORT="${EXPORT:-0}"
export RESUME="${RESUME:-0}"
export FORCE="${FORCE:-0}"
# 市场范围：a=仅 A 股（「今日流程」默认口径，过滤港股/ETF step）；
# hk=仅港股；all=全部。显式传 MARKET=all 可恢复全市场。
export MARKET="${MARKET:-a}"

# 默认 DRY_RUN=1 时走 dry-run；否则按 env 决定
RUN_ARGS=(run --all --market "$MARKET")
[ "$DRY_RUN" = "1" ] && RUN_ARGS+=(--dry-run)
[ "$RESUME" = "1" ] && RUN_ARGS+=(--resume)
[ "$FORCE" = "1" ] && RUN_ARGS+=(--force)

uv run python scripts/flow_runner.py "${RUN_ARGS[@]}"

echo
echo "════════════════════════════════════════════════════════"
echo "每日流程执行完毕（$(date +%Y-%m-%d\ %H:%M:%S)）"
echo "结果目录：outputs/results/"
echo "════════════════════════════════════════════════════════"
exit $?
