from __future__ import annotations

import json
from datetime import datetime

from .constants import _CST, STATE_FILE


def _now_str() -> str:
    """返回北京时间字符串。"""
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S")


def _load_previous_state() -> dict[str, dict]:
    """加载上次运行的告警状态快照。"""
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_state(results: dict[str, dict]) -> None:
    """保存本次运行的告警状态快照。"""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


def _diff_state(
    current: dict[str, dict], previous: dict[str, dict]
) -> dict[str, str]:
    """对比当前与上次状态，返回 {ticker: change}。

    change 取值：
      - "new"：本次新增告警（上次无）
      - "resolved"：上次有告警，本次已恢复（当前无告警）
      - "persisted"：两次都有告警
      - "clean"：两次都无告警
      - "unchanged"：两次都有告警且告警内容一致（视为无变化）
    """
    changes: dict[str, str] = {}
    all_tickers = set(current) | set(previous)
    for ticker in all_tickers:
        cur = current.get(ticker, {})
        prev = previous.get(ticker, {})
        cur_alerts = set(cur.get("alerts", []))
        prev_alerts = set(prev.get("alerts", []))
        cur_has = bool(cur_alerts)
        prev_has = bool(prev_alerts)

        if cur_has and not prev_has:
            changes[ticker] = "new"
        elif prev_has and not cur_has:
            changes[ticker] = "resolved"
        elif cur_has and prev_has:
            changes[ticker] = "unchanged" if cur_alerts == prev_alerts else "persisted"
        else:
            changes[ticker] = "clean"
    return changes
