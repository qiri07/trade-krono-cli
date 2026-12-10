"""流程 checkpoint（断点续传状态文件）的读写与路径解析。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from scripts._utils import expected_trading_day

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def checkpoint_path() -> Path:
    """返回当天 flow checkpoint 文件路径（results 目录）。"""
    results_dir = Path(
        os.getenv("TRADING_KRONO_RESULTS_DIR", str(PROJECT_ROOT / "outputs" / "results"))
    )
    return results_dir / f"flow_checkpoint_{expected_trading_day()}.json"


def load_checkpoint(path: Path) -> dict[str, str]:
    """从给定路径加载 step 执行状态（缺失或损坏时返回空字典）。"""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    steps = data.get("steps")
    if not isinstance(steps, dict):
        return {}
    return {str(k): str(v) for k, v in steps.items()}


def save_checkpoint(statuses: dict[str, str], path: Path) -> None:
    """把当天 step 执行状态写入给定路径的 checkpoint 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"date": expected_trading_day(), "steps": statuses}, ensure_ascii=False),
        encoding="utf-8",
    )
