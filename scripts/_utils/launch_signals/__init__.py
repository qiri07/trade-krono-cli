"""scripts._utils.launch_signals — 大行情启动信号计算模块（包）。

融合五大模型（文心一言 / 腾讯元宝 / DeepSeek / 通义千问 / 智谱 ChatGLM）
对“大行情启动前夕”量能与价格特征的经验与量化结论，提供可复用的
纯计算函数，供 scripts/launch_signal_scan.py 及 combined_stock_analysis
交集汇总调用。

所有函数为纯计算，不涉及网络 I/O 和数据库读写，便于单元测试。

子模块划分：
  models     — LaunchSignalParams / LaunchSignalResult 数据模型
  indicators — compute_obv / compute_atr / _consecutive_true_count 基础指标
  kill_switch — check_kill_switch 一票否决条件
  buildup     — check_buildup_quality 蓄势质量（30 分）
  ignition    — check_ignition_strength 点火强度（25 分）
  confirmation — check_confirmation_quality 确认质量（30 分）
  environment — check_environment_logic 环境与逻辑（15 分）
  orchestrator — _find_recent_breakout / compute_launch_signal 总编排

保持与原单模块 scripts/_utils/launch_signals.py 完全一致的公开 API。
"""

from __future__ import annotations

from .buildup import check_buildup_quality
from .confirmation import check_confirmation_quality
from .environment import check_environment_logic
from .ignition import check_ignition_strength
from .indicators import _consecutive_true_count, compute_atr, compute_obv
from .kill_switch import check_kill_switch
from .models import LaunchSignalParams, LaunchSignalResult
from .orchestrator import _find_recent_breakout, compute_launch_signal

__all__ = [
    "LaunchSignalParams",
    "LaunchSignalResult",
    "check_buildup_quality",
    "check_confirmation_quality",
    "check_environment_logic",
    "check_ignition_strength",
    "check_kill_switch",
    "compute_atr",
    "compute_launch_signal",
    "compute_obv",
    "_consecutive_true_count",
    "_find_recent_breakout",
]
