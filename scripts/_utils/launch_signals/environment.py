"""scripts._utils.launch_signals.environment — 环境与逻辑评分（15 分）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

from scripts.indicators import calc_ma

from .models import LaunchSignalParams


def check_environment_logic(
    close: pd.Series,
    volume: pd.Series,
    params: LaunchSignalParams,
    board_codes: set[str] | None = None,
) -> tuple[float, list[str], dict[str, object]]:
    """检查环境与逻辑（15 分）。

    包括：板块共振（若传入 board_codes）、大盘环境（简化为近期趋势）。

    Parameters
    ----------
    close : pd.Series
        收盘价序列。
    volume : pd.Series
        成交量序列。
    params : LaunchSignalParams
        信号参数。
    board_codes : set[str] | None
        同板块其他已触发启动信号的 ticker 集合，用于判断板块共振。

    Returns:
        (得分, 理由列表, 指标明细)。
    """
    score = 0.0
    reasons: list[str] = []
    metrics: dict[str, object] = {}

    # 板块共振：同板块 ≥2 只同步启动
    board_count = len(board_codes) if board_codes else 0
    metrics["board_resonance_count"] = board_count
    if board_count >= 2:
        score += params.weight_env * 0.6
        reasons.append(f"板块共振（同板块 {board_count} 只同步启动）")
    elif board_count == 1:
        score += params.weight_env * 0.2
        reasons.append("板块仅本票启动，孤岛风险")
    else:
        reasons.append("无板块共振信息")

    # 大盘环境：近 20 日均线向上（简化版，实际可叠加指数数据）
    if len(close) >= 21:
        ma20 = calc_ma(close, 20)
        m60 = calc_ma(close, 60)
        try:
            if float(ma20.iloc[-1]) > float(m60.iloc[-1]):
                score += params.weight_env * 0.4
                reasons.append("大盘/个股 MA20 > MA60，环境偏强")
            else:
                reasons.append("MA20 ≤ MA60，环境偏弱")
        except (TypeError, ValueError):
            reasons.append("均线数据不足，跳过环境趋势评分")
    else:
        reasons.append("数据长度不足，跳过环境趋势评分")

    return score, reasons, metrics
