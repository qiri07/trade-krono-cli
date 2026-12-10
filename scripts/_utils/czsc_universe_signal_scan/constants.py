"""scripts._utils.czsc_universe_signal_scan.constants — 项目路径、信号配置与常量。"""

from __future__ import annotations

import os
from pathlib import Path

# ── 路径 ─────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parents[3]  # scripts/_utils/czsc_universe_signal_scan -> 项目根
BARS_DIR = PROJECT_ROOT / "outputs/czsc_bars"
OUT_DIR = PROJECT_ROOT / "outputs/czsc_signal_scan"
LOG_DIR = PROJECT_ROOT / "outputs/logs"

# 只导出 sh/sz/bj 的标的（去掉 hk）
VALID_PREFIXES = ("sh.", "sz.", "bj.")

# 选股信号配置：笔向上 AND 20日均线多头 AND NOT 跌停
SIGNALS_CONFIG: list[dict[str, object]] = [
    {"name": "cxt_bi_status_V230101", "freq": "日线"},
    {"name": "tas_ma_base_V221101", "freq": "日线", "di": 1, "timeperiod": 20, "ma_type": "SMA"},
    {"name": "bar_zdt_V230331", "freq": "日线", "di": 1},
]
CONDITION: dict[str, object] = {
    "name": "日线笔向上_均线多头",
    "operate": "开多",
    "signals_all": [
        "日线_D1_表里关系V230101_向上_任意_任意_0",
        "日线_D1SMA#20_分类V221101_多头_任意_任意_0",
    ],
    "signals_not": ["日线_D1_涨跌停V230331_跌停_任意_任意_0"],
}

# 额外信号（三买 + 笔向上）
SIGNALS_CONFIG_THIRD_BUY: list[dict[str, object]] = [
    {"name": "cxt_third_buy_V230228", "freq": "日线", "di": 1},
    {"name": "cxt_bi_status_V230101", "freq": "日线"},
]
CONDITION_THIRD_BUY: dict[str, object] = {
    "name": "日线三买_笔向上",
    "operate": "开多",
    "signals_all": [
        "日线_D1_三买辅助V230228_三买_任意_任意_0",
        "日线_D1_表里关系V230101_向上_任意_任意_0",
    ],
}

MIN_BARS = 60
INIT_N = 250
WORKERS = int(os.cpu_count() or 8)
