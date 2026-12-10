"""scripts._utils.launch_signals.models — 启动信号参数与结果数据模型。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LaunchSignalParams:
    """大行情启动信号的可调阈值参数。

    所有阈值均为五模型综合后的经验初值，建议在自有历史数据上做
    样本外回测标定后再用于实盘。
    """

    # ── 蓄势质量（30 分）──
    vol_dry_ratio: float = 0.30
    min_dry_days: int = 10
    ma_squeeze_pct: float = 0.03
    ma_squeeze_days: int = 10
    vol_squeeze_percentile: float = 0.30
    lookback_days: int = 5

    # ── 点火强度（25 分）──
    breakout_min_pct: float = 0.02
    breakout_max_pct: float = 0.05
    vr_min: float = 1.5
    vr_max: float = 3.0
    turnover_min: float = 0.05
    turnover_max: float = 0.10
    turnover_warn: float = 0.15

    # ── 确认质量（30 分，权重最高）──
    confirm_days: int = 3
    pullback_vol_ratio_max: float = 0.5
    vol_center_shift_min: float = 1.2

    # ── 评分权重 ──
    weight_buildup: float = 30.0
    weight_ignition: float = 25.0
    weight_confirm: float = 30.0
    weight_env: float = 15.0


@dataclass(frozen=True)
class LaunchSignalResult:
    """单只股票的启动信号计算结果。

    Attributes:
        ticker: 带前缀 ticker，如 sh.600519。
        signal: 是否触发启动信号（未被 kill-switch 一票否决且总分达标）。
        score: 综合得分（0~100）。
        reasons: 触发的正向理由列表。
        kill_switch: 被触发的证伪条件列表（非空时 signal 一定为 False）。
        metrics: 关键指标快照，便于落盘与展示。
    """

    ticker: str
    signal: bool
    score: float
    reasons: list[str]
    kill_switch: list[str]
    metrics: dict[str, object]
