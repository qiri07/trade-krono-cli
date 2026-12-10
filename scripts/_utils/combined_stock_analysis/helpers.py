"""scripts._utils.combined_stock_analysis.helpers — 序列化与反序列化辅助函数。

从 combined_stock_analysis.py 拆分，负责：
  - RiskAlert → JSON 友好 dict
  - payload 取 float / int 字段
  - 从落盘 JSON 还原 KronosForecastResult / BacktestView
"""

from __future__ import annotations

from scripts.combined_stock_models import BacktestView
from trade_krono_cli.domain import KronosForecastResult


def _serialize_risk_alert(alert: object) -> dict[str, object]:
    """把 RiskAlert 序列化为 JSON 友好的 dict（枚举转字符串）。"""
    level = getattr(alert, "level", None)
    level_value = getattr(level, "value", level)
    return {
        "level": level_value,
        "message": getattr(alert, "message", ""),
        "ticker": getattr(alert, "ticker", None),
        "metric": getattr(alert, "metric", None),
        "value": getattr(alert, "value", None),
        "threshold": getattr(alert, "threshold", None),
    }


def _as_float(payload: dict[str, object], key: str) -> float | None:
    """从 payload 取 float 字段（非数字视为 None）。"""
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_int(payload: dict[str, object], key: str, default: int = 0) -> int:
    """从 payload 取 int 字段（非数字返回默认值）。"""
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _kronos_from_payload(
    payload: object, ticker: str, date_str: str
) -> KronosForecastResult | None:
    """从落盘 JSON 的 kronos 段还原 KronosForecastResult（无数据返回 None）。"""
    if not isinstance(payload, dict):
        return None
    direction = payload.get("direction")
    expected = _as_float(payload, "expected_change_pct")
    if not direction and expected is None:
        return None
    band = {
        "low": _as_float(payload, "confidence_low"),
        "high": _as_float(payload, "confidence_high"),
    }
    return KronosForecastResult(
        ticker=ticker,
        eval_date=date_str,
        horizon=_as_int(payload, "horizon"),
        last_close=_as_float(payload, "last_close"),
        predicted_close_final=_as_float(payload, "predicted_close"),
        expected_change_pct=expected,
        direction=str(direction) if direction else None,
        volatility_proxy=_as_float(payload, "volatility_proxy"),
        confidence_band=band,
    )


def _backtest_from_payload(payload: object) -> BacktestView | None:
    """从落盘 JSON 的 backtest 段还原 BacktestView（无数据返回 None）。"""
    if not isinstance(payload, dict) or not payload.get("available"):
        return None
    return BacktestView(
        total_return_pct=_as_float(payload, "total_return_pct"),
        sharpe_ratio=_as_float(payload, "sharpe_ratio"),
        max_drawdown_pct=_as_float(payload, "max_drawdown_pct"),
        win_rate_pct=_as_float(payload, "win_rate_pct"),
        n_trades=_as_int(payload, "n_trades"),
        n_signals=_as_int(payload, "n_signals"),
        horizon_days=_as_int(payload, "horizon_days"),
        window_days=_as_int(payload, "window_days"),
        available=True,
    )


__all__ = [
    "_serialize_risk_alert",
    "_as_float",
    "_as_int",
    "_kronos_from_payload",
    "_backtest_from_payload",
]
