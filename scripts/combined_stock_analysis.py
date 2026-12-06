#!/usr/bin/env python3
"""综合选股汇总结算：多因子共振分析 + AI 核实 + 飞书推送（汇总 + 逐只）。

对当日筛选流程中「多条选股线共有的股票」做因子簇加权共振分析：
  4 大因子簇：价值/质量、趋势动量、结构形态、资金筹码
  每簇内取最强信号，跨簇加权共振 + 跨簇共振加成

用法：
  uv run python scripts/combined_stock_analysis.py
  uv run python scripts/combined_stock_analysis.py --date 2026-10-15 --min-score 0.25
  uv run python scripts/combined_stock_analysis.py --push 0   # 跳过飞书推送
  uv run python scripts/combined_stock_analysis.py --per-stock-push 0  # 跳过逐只推送
  uv run python scripts/combined_stock_analysis.py --kronos 1 --backtest 1  # 卡片含预测+回测
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

from scripts._utils import expected_trading_day, load_metadata_index
from scripts.combined_stock_analyze import analyze_candidates, attach_backtest, attach_kronos
from scripts.combined_stock_cards import (
    _build_combined_card,
    _get_stock_name_from_metadata,
    _llm_view,
    _push_per_stock,
)
from scripts.combined_stock_collect import (
    _SOURCE_LABELS,
    _normalize_code,
    collect_source_sets,
    normalize_source_sets,
)
from scripts.combined_stock_intersect import build_intersection
from scripts.combined_stock_models import BacktestView, StockCandidate
from scripts.daily_analysis import ai_verify
from scripts.feishu_utils import push_feishu
from trade_krono_cli.cli_commands.core import _load_env
from trade_krono_cli.config import get_settings
from trade_krono_cli.domain import KronosForecastResult
from trade_krono_cli.factor_clusters import (
    build_resonance_result,
    filter_by_resonance,
    get_cluster_weights,
)
from trade_krono_cli.market_state import MarketState, identify_market_state
from trade_krono_cli.research_db import get_research  # noqa: PLC0415
from trade_krono_cli.risk_manager import SignalType, assess_signal_risk

# ─────────────────────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────────────────────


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


def load_analyzed_details(
    path: Path, date_str: str
) -> dict[str, StockCandidate]:
    """读取 combined_intersection JSON 中的 analyzed 明细，供卡片前 10 名展示。

    Args:
        path: ``outputs/results/combined_intersection_<YYYYMMDD>.json``。
        date_str: 日期字符串（YYYY-MM-DD），用于还原 Kronos 结果。

    Returns:
        ``{裸代码 与 带前缀 ticker: StockCandidate}`` 双键索引；文件缺失返回空字典。
    """
    if not path.exists():
        logger.warning(f"⚠️ 明细文件缺失：{path}，前 10 名仅显示名称与交集次数")
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"⚠️ 明细文件解析失败：{path}，{e}")
        return {}

    analyzed = data.get("analyzed", []) if isinstance(data, dict) else []
    details: dict[str, StockCandidate] = {}
    for item in analyzed:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        sources = [str(s) for s in item.get("sources") or []]
        cand = StockCandidate(
            code=code,
            hit_count=_as_int(item, "hit_count"),
            sources=sources,
            analysis={
                "name": str(item.get("name") or ""),
                "trend": str(item.get("trend") or ""),
                "ma_signal": str(item.get("ma_signal") or ""),
                "vol_signal": str(item.get("vol_signal") or ""),
                "score": item.get("score", 0),
                "pe_ttm": item.get("pe_ttm"),
                "pb": item.get("pb"),
                "valuation_score": item.get("valuation_score"),
                "valuation_conclusion": str(item.get("valuation_conclusion") or ""),
            },
        )
        cand.kronos = _kronos_from_payload(item.get("kronos"), code, date_str)
        cand.backtest = _backtest_from_payload(item.get("backtest"))
        details[code] = cand
        prefixed = _normalize_code(code)
        if prefixed is not None:
            details.setdefault(prefixed, cand)
    logger.info(f"📄 已加载明细：{len(analyzed)} 只（{path.name}）")
    return details


def _build_candidate_entry(c: StockCandidate) -> dict[str, object]:
    """构造单只候选的 JSON 条目（包含共振/风控/技术/基本面/回测）。"""
    entry: dict[str, object] = {
        "code": c.code,
        "hit_count": c.hit_count,
        "sources": list(c.sources),
    }
    if c.analysis is not None:
        entry.update(
            {
                **c.tech.to_payload(),
                **c.fund.to_payload(),
                "kronos": c.kronos_view.to_payload() if c.kronos is not None else None,
                "backtest": (
                    c.backtest.to_payload() if c.backtest is not None else None
                ),
            }
        )
    else:
        entry["name"] = _get_stock_name_from_metadata(c.code) or ""
        entry["trend"] = ""
        entry["ma_signal"] = ""
        entry["vol_signal"] = ""
        entry["score"] = 0
        entry["close"] = None
        entry["ma5"] = None
        entry["pe_ttm"] = None
        entry["pb"] = None
        entry["valuation_score"] = None
        entry["valuation_conclusion"] = ""
        entry["kronos"] = None
        entry["backtest"] = None

    # 新增：共振与风控数据
    if c.resonance_data:
        entry["resonance"] = c.resonance_data
    entry["risk_level"] = c.risk_level if c.risk_level else None
    entry["risk_alerts"] = c.risk_alerts if c.risk_alerts else []
    entry["filter_paths"] = c.filter_paths if c.filter_paths else []

    return entry


def _build_out_payload(
    *,
    date: str,
    source_sets: dict[str, set[str]],
    analyzed: list[StockCandidate],
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    """构建汇总 JSON 公共字段，由 replay 模式与主流程共用。

    统一输出 date / source_counts / analyzed，extra 字段由调用方补充。
    """
    payload: dict[str, object] = {
        "date": date,
        "source_counts": {k: len(v) for k, v in source_sets.items()},
        "analyzed": [_build_candidate_entry(c) for c in analyzed],
    }
    if extra:
        payload.update(extra)
    return payload


def _write_intersection_json(
    cands: list[StockCandidate],
    analyzed: list[StockCandidate],
    source_sets: dict[str, set[str]],
    args: argparse.Namespace,
    out_file: Path,
) -> None:
    """构造并写出交集汇总 JSON（所有候选均包含，未分析的补名称）。

    kronos / backtest 字段在 Step 5.5/5.6 之后已填充。

    Args:
        cands: 全量交集候选（已按命中条数排序）。
        analyzed: 已做技术分析的候选子集。
        source_sets: 各选股线命中代码集合。
        args: CLI 参数解析结果。
        out_file: 汇总 JSON 输出路径。
    """
    # 按交集次数降序排列，与飞书卡片展示顺序一致
    all_cands = sorted(cands, key=lambda c: -c.hit_count)
    out_payload = _build_out_payload(
        date=args.date,
        source_sets=source_sets,
        analyzed=all_cands,
        extra={
            "min_sources": args.min_sources,
            "intersection_total": len(cands),
            "analyzed_count": len(analyzed),
        },
    )
    out_file.write_text(
        json.dumps(out_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(
        f"💾 结果已保存: {out_file} （{len(all_cands)} 只候选，其中 {len(analyzed)} 只已技术分析）"
    )


def main() -> None:
    """主流程：多因子共振分析 → 技术分析 → 风控评估 → AI 核实 → 飞书推送。"""
    parser = argparse.ArgumentParser(description="综合选股多因子共振分析 + 飞书推送")
    parser.add_argument(
        "--date",
        default=expected_trading_day(),
        help="分析日期 YYYY-MM-DD（默认最近交易日）",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=0.25,
        help="最低共振综合分（0-1，默认 0.25）",
    )
    parser.add_argument(
        "--min-clusters",
        type=int,
        default=2,
        help="最少命中因子簇数（默认 2）",
    )
    parser.add_argument(
        "--min-sources",
        type=int,
        default=4,
        help="最少命中选股线数（传统交集模式，默认 4）",
    )
    parser.add_argument(
        "--a-stock-screen",
        type=int,
        default=1,
        help="是否对候选做 A股 筛选硬过滤（1=是，0=否；默认 1）",
    )
    parser.add_argument(
        "--max-analyze",
        type=int,
        default=60,
        help="最多对前 N 只做技术分析（默认 60）",
    )
    parser.add_argument(
        "--push",
        type=int,
        default=1,
        help="是否飞书推送（1=是，0=否，默认 1）",
    )
    parser.add_argument(
        "--per-stock-push",
        type=int,
        default=1,
        help="是否逐只推送飞书（1=是，0=否；默认 1）",
    )
    parser.add_argument(
        "--per-stock-limit",
        type=int,
        default=10,
        help="逐只推送最多前 N 只（默认 10；<=0 表示不限）",
    )
    parser.add_argument(
        "--kronos",
        type=int,
        default=0,
        help="对候选跑 Kronos 预测（1=是，0=否，默认 0）",
    )
    parser.add_argument(
        "--backtest",
        type=int,
        default=0,
        help="对候选做历史信号回测（1=是，0=否，默认 0）",
    )
    parser.add_argument(
        "--backtest-days",
        type=int,
        default=90,
        help="回测信号回溯窗口（天，默认 90）",
    )
    parser.add_argument(
        "--backtest-horizon",
        type=int,
        default=5,
        help="回测持仓周期（交易日，默认 5）",
    )
    parser.add_argument(
        "--filter-mode",
        type=str,
        default="union",
        choices=["resonance", "legacy", "union", "intersection"],
        help="过滤模式：resonance=仅共振过滤，legacy=仅传统交集，union=两者并集，intersection=两者取交（默认 union）",
    )
    parser.add_argument(
        "--strict",
        type=int,
        default=0,
        help="严格模式：依赖文件缺失时直接失败（1=是，0=仅告警，默认 0）",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="仅重放已有汇总：收集来源集合 → 交集 → 卡片，不跑共振/技术/AI/Kronos/回测/研究库",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="卡片文本输出路径（仅 --replay 生效；默认 outputs/results/combined_report_<YYYYMMDD>.txt）",
    )
    parser.add_argument(
        "--detail-json",
        default=None,
        help="analyzed 明细 JSON 路径（仅 --replay 生效；默认 outputs/results/combined_intersection_<YYYYMMDD>.json）",
    )
    args = parser.parse_args()

    _load_env()

    logger.info("=" * 60)
    logger.info(
        f"🔗 综合选股多因子共振分析启动  日期={args.date}  min_score={args.min_score}  min_clusters={args.min_clusters}"
    )
    logger.info("=" * 60)

    # ── 重放模式：基于已有汇总明细生成卡片并推送，不跑共振/技术/AI/Kronos/回测/研究库 ──
    if args.replay:
        dc = args.date.replace("-", "")
        results_dir = Path(get_settings().results_dir)
        source_sets = normalize_source_sets(collect_source_sets(args.date))
        detail_path = (
            Path(args.detail_json)
            if args.detail_json
            else results_dir / f"combined_intersection_{dc}.json"
        )
        logger.info(
            "各选股线命中数量："
            + " ".join(
                f"{_SOURCE_LABELS.get(k, k)}={len(v)}" for k, v in source_sets.items()
            )
        )
        replay_cands = build_intersection(source_sets, args.min_sources)
        logger.info(f"命中 ≥{args.min_sources} 条选股线的股票：{len(replay_cands)} 只")
        detail_path = results_dir / f"combined_intersection_{dc}.json"
        details = load_analyzed_details(detail_path, args.date)
        card = _build_combined_card(
            replay_cands,
            args.date,
            source_sets,
            total=len(replay_cands),
            min_sources=args.min_sources,
            analyzed_map=details,
        )
        out_path = Path(args.out or str(results_dir / f"combined_report_{dc}.txt"))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(card, encoding="utf-8")
        logger.info(f"💾 卡片已保存：{out_path}")
        if args.push:
            ok = push_feishu(
                "text",
                content=card,
                title=f"🔗 {args.date} 多线共振综合选股（重放）",
            )
            logger.info(f"{'✅' if ok else '❌'} 飞书汇总推送{'成功' if ok else '失败'}")
        else:
            logger.info("已跳过飞书推送（--push 0）")
        logger.info("=" * 60)
        logger.info(f"综合选股重放完成：{len(replay_cands)} 只")
        logger.info("=" * 60)
        return

    # ── Step 1: 识别市场状态 ─────────────────────────────────────
    market_state_result = identify_market_state()
    market_state = market_state_result.state
    logger.info(
        f"📊 市场状态: {market_state.value} (置信度: {market_state_result.confidence:.2f}, 得分: {market_state_result.score:.2f})"
    )
    logger.info(f"   详情: {market_state_result.details}")

    # ── Step 2: 汇总各选股线代码集合 ─────────────────────────────
    source_sets = collect_source_sets(args.date)
    logger.info(
        "各选股线命中数量：" + " ".join(f"{k}={len(v)}" for k, v in source_sets.items())
    )

    # 显示当前市场状态下的因子簇权重
    weights = get_cluster_weights(market_state.value)
    logger.info("因子簇权重: " + " ".join(f"{k}={v:.0%}" for k, v in weights.items()))

    # ── Step 0.5: 前置校验（P2：确保依赖步骤的输出文件存在且非空）─────────
    # 仅检查 source_sets 中实际存在的来源键；若某来源集合为空，检查对应文件是否存在。
    # 未出现在 source_sets 中的来源（如测试中未 mock 的）不做校验，避免误报。
    dc = args.date.replace("-", "")
    dd = args.date
    results_dir = Path(get_settings().results_dir)
    czsc_dir = Path(get_settings().cache_dir).parent / "czsc_signal_scan"
    _source_file_map: dict[str, Path] = {
        "buffett": results_dir / f"buffett_screen_{dc}.txt",
        "whitelist": results_dir / "buffett_dynamic_whitelist.txt",
        "resonance": results_dir / f"macd_resonance_{dd}.json",
        "multi_head": results_dir / f"multi_head_{dc}.txt",
        "double_ma": results_dir / f"double_ma_golden_cross_{dd}.json",
        "macd_ma": results_dir / f"macd_ma_screener_{dc}.json",
        "six_dim": results_dir / f"six_dim_screen_{dc}.json",
        "launch_signal": results_dir / f"launch_signal_{dc}.json",
    }
    _czsc_files = [
        (czsc_dir / f"matched_bi_ma_{dc}.csv", "czsc_bi_ma"),
        (czsc_dir / f"matched_third_buy_{dc}.csv", "czsc_third_buy"),
    ]
    _missing: list[str] = []
    for src, path in _source_file_map.items():
        codes = source_sets.get(src)
        if codes is not None and not codes and (not path.exists() or path.stat().st_size == 0):
            _missing.append(f"{src}: {path}")
    for path, src_key in _czsc_files:
        codes = source_sets.get(src_key)
        if codes is not None and not codes and (not path.exists() or path.stat().st_size == 0):
            _missing.append(f"czsc: {path}")
    if _missing:
        if args.strict:
            logger.error("❌ 综合选股前置校验失败，以下依赖文件缺失或为空：")
            for m in _missing:
                logger.error(f"   - {m}")
            logger.error("   请先运行相应选股步骤（buffett/resonance/multi_head/double_ma/macd_ma/six_dim/czsc）")
            sys.exit(1)
        # 非严格模式：缺失线按 0 只参与交集，不阻断当日汇总（节假日/零命中日常见）
        logger.warning("⚠️ 以下选股线结果文件缺失或为空，将按 0 只参与交集：")
        for m in _missing:
            logger.warning(f"   - {m}")
    else:
        logger.info("✅ 前置校验通过：所有依赖选股线输出文件存在且非空")

    # ── Step 3: 构建候选池（所有命中任意来源的股票）────────────────────
    all_tickers = set()
    for codes in source_sets.values():
        all_tickers.update(codes)

    candidates = []
    for ticker in all_tickers:
        hit_sources = [src for src, codes in source_sets.items() if ticker in codes]
        if not hit_sources:
            continue
        candidates.append({
            "code": ticker,
            "hit_sources": hit_sources,
        })

    logger.info(f"命中任意选股线的股票：{len(candidates)} 只")

    # ── Step 4: 多因子共振评分 + 风控评估 ──────────────────────────
    logger.info("\n🔬 计算多因子共振评分...")
    # dict 结构在管道各阶段动态增补字段（code/hit_sources/resonance/final_score 等），使用 Any 表示动态键
    resonance_results: list[dict[str, Any]] = []
    for c in cast("list[dict[str, Any]]", candidates):  # Any：动态候选 dict
        # c is dict[str, Any] - mypy type ignore helps with inference
        result = build_resonance_result(c["code"], c["hit_sources"], market_state.value)
        c["resonance"] = result.to_dict()
        c["final_score"] = result.final_score
        c["hit_sources"] = result.hit_sources
        c["hit_count"] = result.hit_count

        # 风控评估
        tech_score = 0.5  # 先给默认值，技术分析后更新
        risk_level, risk_alerts = assess_signal_risk(
            ticker=c["code"],
            signal_type=SignalType.TREND_FOLLOWING,
            technical_score=tech_score,
            market_state=MarketState(market_state.value),
        )
        c["risk_level"] = risk_level.value
        c["risk_alerts"] = [a.__dict__ for a in risk_alerts]

        resonance_results.append(c)

    # 共振过滤（独立路径，记录通过名单用于并集/交集模式）
    resonance_filtered = filter_by_resonance(
        resonance_results,
        min_final_score=args.min_score,
        min_active_clusters=args.min_clusters if hasattr(args, 'min_clusters') else 2,
        market_state=market_state.value,
    )  # type: ignore[assignment]
    resonance_codes = {c["code"] for c in resonance_filtered}

    logger.info(
        f"共振过滤：{len(resonance_results)} → {len(resonance_filtered)} 只 "
        f"(min_score={args.min_score}, min_clusters={args.min_clusters if hasattr(args, 'min_clusters') else 2})"
    )

    # 传统交集过滤（独立路径，记录通过名单用于并集/交集模式）
    # 复用 scripts.combined_stock_intersect.build_intersection（唯一交集实现）
    legacy_filtered: list[dict[str, Any]] = []
    if args.min_sources and args.min_sources > 0:
        legacy_cands = build_intersection(source_sets, args.min_sources)
        legacy_filtered = [
            {
                "code": c.code,
                "hit_sources": list(c.sources),
                "hit_count": c.hit_count,
            }
            for c in legacy_cands
        ]
    legacy_codes = {c["code"] for c in legacy_filtered}
    logger.info(
        f"传统交集过滤（最少 {args.min_sources} 条线）：{len(legacy_filtered)} 只通过"
    )

    # 按 filter_mode 合并两路过滤结果
    filter_mode = args.filter_mode
    if filter_mode == "resonance":
        filtered = resonance_filtered
    elif filter_mode == "legacy":
        filtered = legacy_filtered
    elif filter_mode == "intersection":
        intersection_codes = resonance_codes & legacy_codes
        filtered = [c for c in resonance_filtered if c["code"] in intersection_codes]
    else:  # "union" (默认)
        # 以 resonance_filtered 为主序，补充 legacy 中未被 resonance 覆盖的条目
        legacy_by_code = {c["code"]: c for c in legacy_filtered}
        filtered = list(resonance_filtered)
        for c in legacy_filtered:
            if c["code"] not in resonance_codes:
                filtered.append(legacy_by_code[c["code"]])
        filtered.sort(key=lambda x: -x.get("final_score", 0))

    # union 模式后过滤：确保所有候选 hit_count >= min_sources
    if filter_mode == "union" and args.min_sources and args.min_sources > 0:
        before = len(filtered)
        filtered = [c for c in filtered if c.get("hit_count", 0) >= args.min_sources]
        if len(filtered) < before:
            logger.info(
                f"  ⏭️ union 后过滤：剔除 {before - len(filtered)} 只交集不足 {args.min_sources} 次的候选"
            )

    # 为每条候选标记通过的过滤路径
    for c in filtered:
        c["filter_paths"] = []
        if c["code"] in resonance_codes:
            c["filter_paths"].append("resonance")
        if c["code"] in legacy_codes:
            c["filter_paths"].append("legacy")

    logger.info(
        f"综合过滤（mode={filter_mode}）：{len(resonance_results)} → {len(filtered)} 只 "
        f"(resonance={len(resonance_filtered)}, legacy={len(legacy_filtered)}, "
        f"min_score={args.min_score}, min_clusters={args.min_clusters if hasattr(args, 'min_clusters') else 2}, min_sources={args.min_sources})"
    )

    # ── Step 4.5: A股筛选硬过滤 ──────────────────────────────────
    if args.a_stock_screen:
        logger.info("\n🧹 对共振候选做 A股 筛选硬过滤...")
        from scripts.a_stock_screen.screener import screen_a_stock_candidates

        meta = load_metadata_index()
        cand_codes: list[str] = [c["code"] for c in cast("list[dict[str, Any]]", filtered)]  # Any：动态候选 dict
        passed_codes, screen_details = screen_a_stock_candidates(
            cand_codes, args.date, metadata=meta
        )
        passed_set = set(passed_codes)

        filtered_out: list[dict[str, Any]] = [c for c in cast("list[dict[str, Any]]", filtered) if c["code"] not in passed_set]  # Any：动态候选 dict
        filtered = [c for c in cast("list[dict[str, Any]]", filtered) if c["code"] in passed_set]  # Any：动态候选 dict

        logger.info(
            f"A股筛选：候选 {len(cand_codes)} 只，通过 {len(filtered)} 只，"
            f"剔除 {len(filtered_out)} 只"
        )
        for c in filtered_out[:10]:
            detail = screen_details.get(c["code"])
            reasons = detail.fail_reasons if detail else []
            cname = (meta.get(c["code"]) or {}).get("name", "")
            logger.info(
                f"  ❌ 剔除 {c['code']} ({cname}): {'; '.join(reasons)}"
            )
    else:
        logger.info("\n⏭️  已跳过 A股 筛选硬过滤（--a-stock-screen 0）")

    # 转为 StockCandidate 对象
    cands: list[StockCandidate] = []
    for c in cast("list[dict[str, Any]]", filtered)[:args.max_analyze]:  # Any：动态候选 dict
        sources = list(c.get("hit_sources", []))
        cand = StockCandidate(code=c["code"], sources=sources, hit_count=len(sources))
        cand.resonance_data = c.get("resonance")
        cand.risk_level = c.get("risk_level")
        cand.risk_alerts = c.get("risk_alerts")
        cand.filter_paths = c.get("filter_paths", [])
        cands.append(cand)

    # ── Step 5: 对候选做技术分析 ─────────────────────────────────
    logger.info(f"\n📈 对前 {len(cands)} 只候选做技术分析...")
    analyzed_raw = analyze_candidates(cands, args.date, len(cands))
    analyzed: list[StockCandidate] = cast("list[StockCandidate]", analyzed_raw)

    # 更新技术面评分到共振结果
    for cand_obj in analyzed:
        tech_score = cand_obj.tech.score / 100.0 if cand_obj.tech else 0.5
        # 重新评估风险
        risk_level, risk_alerts = assess_signal_risk(
            ticker=cand_obj.code,
            signal_type=SignalType.TREND_FOLLOWING,
            technical_score=tech_score,
            market_state=MarketState(market_state.value),
        )
        cand_obj.risk_level = risk_level.value
        cand_obj.risk_alerts = [_serialize_risk_alert(a) for a in risk_alerts]

    # 按共振综合分排序
    analyzed.sort(key=lambda c: -c.resonance_data.get("final_score", 0) if c.resonance_data else 0)
    logger.info(f"  有效技术分析结果：{len(analyzed)} 只")

    # ── Step 5: AI 核实（聚合交集 + 多线共振视角）────────────────
    logger.info("🤖 启动 AI 核实...")
    ai_summary = ""
    try:
        ai_results_for_llm = [_llm_view(c) for c in analyzed]
        ai_result = ai_verify(ai_results_for_llm, args.date)
        ai_summary = (
            f"分析摘要：{ai_result.get('analysis_summary', '')}\n"
            f"Top 推荐：{ai_result.get('top_picks', '')}\n"
            f"风险提示：{ai_result.get('risk_alerts', '')}\n"
            f"结论：{ai_result.get('conclusion', '')}"
        )
        if ai_result.get("analysis_summary", "").startswith("LLM"):
            logger.info("AI 核实跳过：LLM 未配置")
        else:
            logger.info(
                f"AI 核实完成：{ai_result.get('analysis_summary', '')[:80]}"
            )
    except Exception as e:
        logger.warning(f"AI 核实失败（不影响推送）: {e}")
        ai_summary = ""

    # ── Step 5.5: Kronos 预测（可选，推送前填充，写入卡片与 LLM 视图）─
    if args.kronos:
        logger.info("🧠 启动 Kronos 预测...")
        attach_kronos(analyzed, args.date)

    # ── Step 5.6: 历史回测（可选，逐只信号回测，写入卡片）───────
    if args.backtest:
        logger.info(
            f"📈 启动历史回测（窗口 {args.backtest_days} 天，"
            f"horizon {args.backtest_horizon} 日）..."
        )
        attach_backtest(analyzed, args.date, args.backtest_days, args.backtest_horizon)

    # ── Step 6: 写出汇总 JSON（含共振/风控/kronos/backtest 字段）────
    dc = args.date.replace("-", "")
    out_file = Path(get_settings().results_dir) / f"combined_intersection_{dc}.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)

    all_cands = sorted(analyzed, key=lambda c: -c.resonance_data.get("final_score", 0) if c.resonance_data else 0)
    out_payload = _build_out_payload(
        date=args.date,
        source_sets=source_sets,
        analyzed=all_cands,
        extra={
            "market_state": market_state_result.to_dict(),
            "filter_mode": args.filter_mode,
            "min_score": args.min_score,
            "min_clusters": args.min_clusters if hasattr(args, 'min_clusters') else 2,
            "min_sources": args.min_sources,
            "cluster_weights": dict(get_cluster_weights(market_state.value)),
            "candidates_total": len(analyzed),
        },
    )
    out_file.write_text(
        json.dumps(out_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(f"💾 结果已保存: {out_file} （{len(all_cands)} 只候选）")

    # ── Step 6.5: 生成可读 Markdown 报告（雷达图 / 市场状态 / 风控 / 回测）──
    try:
        from scripts.combined_stock_markdown import write_markdown_report  # noqa: PLC0415

        write_markdown_report(out_payload, out_file.parent)
    except (OSError, ValueError, KeyError) as e:
        logger.warning(f"Markdown 报告生成失败（不影响主流程）: {type(e).__name__}: {e}")

    # ── Step 7: 飞书推送（汇总 + 逐只）───────────────────────────
    if args.push:
        # 7a. 汇总卡片推送
        market_state_info = (
            f"📊 **市场状态**: {market_state_result.state.value}"
            f"（置信度: {market_state_result.confidence:.2f}，得分: {market_state_result.score:.2f}）"
        )
        card = _build_combined_card(
            list(analyzed),  # 传入 analyzed 列表
            args.date,
            source_sets,
            total=len(analyzed),
            min_sources=args.min_sources if hasattr(args, 'min_sources') else 4,
            analyzed_map={c.code: c for c in analyzed},
            market_state_info=market_state_info,
        )
        if ai_summary:
            card += f"\n\n---\n🤖 **AI 核实（多因子共振视角）**\n{ai_summary}"
        ok = push_feishu("text", content=card, title=f"🔗 {args.date} 多因子共振综合选股")
        logger.info(f"{'✅' if ok else '❌'} 飞书汇总推送{'成功' if ok else '失败'}")

        # 7b. 逐只推送
        if args.per_stock_push and analyzed:
            _push_per_stock(analyzed, args.date, limit=args.per_stock_limit)
    else:
        logger.info("已跳过飞书推送（--push 0）")

    # ── Step 8: 写入研究数据库 ───────────────────────────────────
    try:
        research = get_research()
        job_id = research.create_job(
            date=args.date,
            tickers=[c.code for c in analyzed],
            settings=None,
            notes=f"combined_stock_analysis resonance min_score={args.min_score} min_clusters={args.min_clusters if hasattr(args, 'min_clusters') else 2} analyzed={len(analyzed)}",
        )
        research.insert_signals(
            job_id=job_id,
            merged_items=[
                {
                    "ticker": c.code,
                    "rank": idx + 1,
                    "composite_score": c.resonance_data.get("final_score", 0) * 100 if c.resonance_data else 0,
                    "ranking_score": c.tech.score if c.tech else 0,
                    "ta_signal": c.tech.ma_signal if c.tech else None,
                    "ta_confidence": c.tech.score if c.tech else None,
                    "ta_reasoning": (
                        (c.tech.ma_signal or "")[:200] if c.tech else ""
                    ),
                    "kronos_direction": c.kronos.direction if c.kronos else None,
                    "kronos_change_pct": c.kronos.expected_change_pct
                    if c.kronos and c.kronos.expected_change_pct is not None
                    else None,
                    "kronos_prediction_uncertainty": (
                        c.kronos.prediction_uncertainty if c.kronos else None
                    ),
                    "ta_error": None,
                    "kronos_error": None,
                    "signal_assessment_json": json.dumps(
                        {
                            "command_score": c.tech.score if c.tech else 0,
                            "sources": list(c.sources),
                            "hit_count": c.resonance_data.get("hit_count", 0) if c.resonance_data else 0,
                            "final_score": c.resonance_data.get("final_score", 0) if c.resonance_data else 0,
                            "risk_level": c.risk_level,
                        },
                        ensure_ascii=False,
                    ),
                    "expected_value": None,
                    "conflict": "",
                }
                for idx, c in enumerate(analyzed)
            ],
        )
        logger.info(f"📊 已写入 research_db：job_id={job_id}，{len(analyzed)} 条信号")
    except Exception as e:
        logger.warning(f"写入 research_db 失败（不影响结果输出）：{e}")

    logger.info("=" * 60)
    logger.info(
        f"综合选股多因子共振分析完成：候选 {len(analyzed)} 只"
        f"{'（仅汇总卡片）' if args.push else ''}"
    )
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
