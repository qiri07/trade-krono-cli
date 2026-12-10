"""scripts._utils.launch_signal_scan.params — 启动信号参数放宽与网格搜索。"""

from __future__ import annotations

from scripts._utils.launch_signals import LaunchSignalParams


def _tune_params(base: LaunchSignalParams, iteration: int) -> LaunchSignalParams:
    """第 iteration 轮的放宽参数（iteration=0 为基准，越大越宽松）。

    用于 --auto-tune：当首轮无信号时，依次放宽缩量、突破幅度、VR、确认天数等
    阈值，并在放宽后的参数下重跑全市场，直至出现信号或达到 max_tune 轮。
    """
    relax = 1.0 + 0.25 * iteration
    return LaunchSignalParams(
        # ── 蓄势质量 ──
        vol_dry_ratio=min(0.7, base.vol_dry_ratio * relax),
        min_dry_days=max(4, base.min_dry_days - 2 * iteration),
        ma_squeeze_pct=min(0.10, base.ma_squeeze_pct * (1 + 0.15 * iteration)),
        ma_squeeze_days=max(4, base.ma_squeeze_days - 2 * iteration),
        vol_squeeze_percentile=min(0.7, base.vol_squeeze_percentile + 0.1 * iteration),
        lookback_days=min(25, base.lookback_days + 5 * iteration),
        # ── 点火强度 ──
        breakout_min_pct=max(0.005, base.breakout_min_pct * (1 - 0.25 * iteration)),
        breakout_max_pct=min(0.15, base.breakout_max_pct + 0.02 * iteration),
        vr_min=max(1.0, base.vr_min - 0.3 * iteration),
        vr_max=min(8.0, base.vr_max + 1.0 * iteration),
        turnover_min=max(0.005, base.turnover_min * (1 - 0.1 * iteration)),
        turnover_max=min(0.40, base.turnover_max * (1 + 0.1 * iteration)),
        turnover_warn=min(0.50, base.turnover_warn * (1 + 0.1 * iteration)),
        # ── 确认质量 ──
        confirm_days=max(1, base.confirm_days - iteration),
        pullback_vol_ratio_max=min(
            0.95, base.pullback_vol_ratio_max + 0.1 * iteration
        ),
        vol_center_shift_min=max(0.7, base.vol_center_shift_min - 0.1 * iteration),
        # ── 权重保持不变 ──
        weight_buildup=base.weight_buildup,
        weight_ignition=base.weight_ignition,
        weight_confirm=base.weight_confirm,
        weight_env=base.weight_env,
    )


def _grid_param_sets(base: LaunchSignalParams) -> list[tuple[str, LaunchSignalParams, float]]:
    """预设多组参数组合，用于网格搜索测试不同启动行情阈值。

    每组返回 (组名, 参数, min_score)。不同组分别放宽不同维度的阈值，
    以挖掘在不同市场环境下可能启动的股票：

    - 基准：默认参数，min_score=60（较严格）
    - 放宽缩量突破：放宽 vol_dry_ratio / breakout_min_pct（适合温和启动）
    - 放宽VR确认：放宽 vr_min / confirm_days（适合低量启动）
    - 放宽均线粘合：放宽 ma_squeeze_pct / ma_squeeze_days（适合均线已粘合未突破）
    - 综合放宽：复用一轮 auto-tune 放宽，min_score=50（最宽松）
    """
    sets: list[tuple[str, LaunchSignalParams, float]] = []

    # 组 0：基准（严格）
    sets.append(("基准", base, 60.0))

    # 组 1：放宽缩量 + 突破幅度（适合温和启动，放宽量能与突破下限）
    p1 = LaunchSignalParams(
        vol_dry_ratio=min(0.7, base.vol_dry_ratio * 1.3),
        min_dry_days=max(4, base.min_dry_days - 2),
        ma_squeeze_pct=base.ma_squeeze_pct,
        ma_squeeze_days=base.ma_squeeze_days,
        vol_squeeze_percentile=min(0.7, base.vol_squeeze_percentile + 0.1),
        lookback_days=min(25, base.lookback_days + 5),
        breakout_min_pct=max(0.005, base.breakout_min_pct * 0.75),
        breakout_max_pct=min(0.15, base.breakout_max_pct + 0.02),
        vr_min=base.vr_min,
        vr_max=base.vr_max,
        turnover_min=base.turnover_min,
        turnover_max=base.turnover_max,
        turnover_warn=min(0.50, base.turnover_warn * 1.1),
        confirm_days=base.confirm_days,
        pullback_vol_ratio_max=min(0.95, base.pullback_vol_ratio_max + 0.1),
        vol_center_shift_min=max(0.7, base.vol_center_shift_min - 0.1),
        weight_buildup=base.weight_buildup,
        weight_ignition=base.weight_ignition,
        weight_confirm=base.weight_confirm,
        weight_env=base.weight_env,
    )
    sets.append(("放宽缩量突破", p1, 55.0))

    # 组 2：放宽 VR + 确认天数（适合低量启动，降低 VR 下限并缩短确认期）
    p2 = LaunchSignalParams(
        vol_dry_ratio=base.vol_dry_ratio,
        min_dry_days=base.min_dry_days,
        ma_squeeze_pct=base.ma_squeeze_pct,
        ma_squeeze_days=base.ma_squeeze_days,
        vol_squeeze_percentile=base.vol_squeeze_percentile,
        lookback_days=base.lookback_days,
        breakout_min_pct=base.breakout_min_pct,
        breakout_max_pct=base.breakout_max_pct,
        vr_min=max(1.0, base.vr_min - 0.5),
        vr_max=min(8.0, base.vr_max + 1.0),
        turnover_min=base.turnover_min,
        turnover_max=base.turnover_max,
        turnover_warn=base.turnover_warn,
        confirm_days=max(1, base.confirm_days - 1),
        pullback_vol_ratio_max=base.pullback_vol_ratio_max,
        vol_center_shift_min=base.vol_center_shift_min,
        weight_buildup=base.weight_buildup,
        weight_ignition=base.weight_ignition,
        weight_confirm=base.weight_confirm,
        weight_env=base.weight_env,
    )
    sets.append(("放宽VR确认", p2, 55.0))

    # 组 3：放宽均线粘合（适合均线已粘合但尚未突破的股票）
    p3 = LaunchSignalParams(
        vol_dry_ratio=base.vol_dry_ratio,
        min_dry_days=max(4, base.min_dry_days - 2),
        ma_squeeze_pct=min(0.10, base.ma_squeeze_pct * 1.3),
        ma_squeeze_days=max(4, base.ma_squeeze_days - 2),
        vol_squeeze_percentile=base.vol_squeeze_percentile,
        lookback_days=min(25, base.lookback_days + 5),
        breakout_min_pct=base.breakout_min_pct,
        breakout_max_pct=base.breakout_max_pct,
        vr_min=base.vr_min,
        vr_max=base.vr_max,
        turnover_min=base.turnover_min,
        turnover_max=base.turnover_max,
        turnover_warn=base.turnover_warn,
        confirm_days=base.confirm_days,
        pullback_vol_ratio_max=base.pullback_vol_ratio_max,
        vol_center_shift_min=base.vol_center_shift_min,
        weight_buildup=base.weight_buildup,
        weight_ignition=base.weight_ignition,
        weight_confirm=base.weight_confirm,
        weight_env=base.weight_env,
    )
    sets.append(("放宽均线粘合", p3, 55.0))

    # 组 4：综合放宽（复用一轮 auto-tune 放宽，min_score=50，最宽松）
    p4 = _tune_params(base, 1)
    sets.append(("综合放宽", p4, 50.0))

    return sets
