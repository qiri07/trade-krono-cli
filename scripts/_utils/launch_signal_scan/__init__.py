"""scripts._utils.launch_signal_scan — 大行情启动信号扫描器（包）。

将原单模块 scripts/launch_signal_scan.py 的逻辑拆分为焦点子模块：
  kline      — _ticker_to_code6 / _load_kline_from_cache  K 线缓存读取与复权清洗
  entry      — _lookup_meta / _build_launch_signal_entry  单只信号 JSON 条目构造
  params     — _tune_params / _grid_param_sets  参数放宽与网格搜索
  scan       — _run_scan_once / run_scan  单次扫描与总编排
  push       — _push_feishu  飞书推送

CLI 入口保留在 scripts/launch_signal_scan.py（argparse + main），该包仅承载
纯逻辑，便于复用与单元测试。飞书推送在测试/干跑中应通过 --no-push 禁用。
"""

from __future__ import annotations

from .entry import _build_launch_signal_entry, _lookup_meta
from .kline import _load_kline_from_cache, _ticker_to_code6
from .params import _grid_param_sets, _tune_params
from .push import _push_feishu
from .scan import _run_scan_once, run_scan

__all__ = [
    "_build_launch_signal_entry",
    "_grid_param_sets",
    "_load_kline_from_cache",
    "_lookup_meta",
    "_push_feishu",
    "_run_scan_once",
    "_ticker_to_code6",
    "_tune_params",
    "run_scan",
]
