#!/usr/bin/env python3
"""
全市场 CZSC 缠论信号扫描任务（shim，向后兼容）。

功能：
1. DB → parquet 转换（增量：只转换最新日期有更新的标的）
2. 全市场信号计算（并行，8 进程，约 2 分钟）
3. 覆盖度校验（当日有行情的标的数 / 总标的数）

调度建议：每个交易日 16:20 执行（收盘后，T+0 可用）

纯逻辑已拆分到 `scripts._utils.czsc_universe_signal_scan` 包，本模块仅保留
CLI 入口 main() 与 `if __name__ == "__main__"` 契约。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 脚本直接运行时 sys.path[0] 指向 scripts/ 目录，需显式加入项目根以便导入 scripts.* 包
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts._utils.czsc_universe_signal_scan import (  # noqa: E402
    CONDITION,
    CONDITION_THIRD_BUY,
    SIGNALS_CONFIG,
    SIGNALS_CONFIG_THIRD_BUY,
    run,
)

__all__ = [
    "CONDITION",
    "CONDITION_THIRD_BUY",
    "SIGNALS_CONFIG",
    "SIGNALS_CONFIG_THIRD_BUY",
    "run",
]


def main() -> int:
    """命令行入口。"""
    ap = argparse.ArgumentParser(description="全市场 CZSC 信号扫描")
    ap.add_argument("--convert-only", action="store_true", help="只做 DB→parquet 增量转换")
    ap.add_argument("--scan-only", action="store_true", help="只跑信号扫描（不转换）")
    ap.add_argument("--asof", default=None, help="截面日期 YYYY-MM-DD，默认最新")
    ap.add_argument(
        "--push",
        type=int,
        default=1,
        help="扫描完成后推送飞书（1=是，默认 1；0=否）",
    )
    args = ap.parse_args()

    return run(
        convert_only=args.convert_only,
        scan_only=args.scan_only,
        asof=args.asof,
        push=args.push,
    )


if __name__ == "__main__":
    sys.exit(main())
