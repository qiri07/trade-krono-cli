"""scripts._utils.flow_runner — 流程 step 注册表与执行器（纯逻辑层）。

核心逻辑已拆分到子模块：
  - checkpoint：checkpoint_path / load_checkpoint / save_checkpoint（断点续传状态文件）
  - execution：_get_today_kline_count / run_step / _suppress_auto_backup（子进程执行）
  - resolver：all_step_names / resolve_enabled_steps / _topo_layers（启用集合与拓扑序）

CLI 入口与需被测试 monkeypatch 的模块级名称绑定保留于
scripts/flow_runner.py 薄 shim，本包仅承担纯逻辑，不含打印与参数解析。
"""

from __future__ import annotations

from .checkpoint import checkpoint_path, load_checkpoint, save_checkpoint  # noqa: F401
from .execution import _get_today_kline_count, _suppress_auto_backup, run_step  # noqa: F401
from .resolver import _topo_layers, all_step_names, resolve_enabled_steps  # noqa: F401

__all__ = [
    "all_step_names",
    "_get_today_kline_count",
    "_suppress_auto_backup",
    "_topo_layers",
    "checkpoint_path",
    "execution",
    "load_checkpoint",
    "resolve_enabled_steps",
    "run_step",
    "save_checkpoint",
]
