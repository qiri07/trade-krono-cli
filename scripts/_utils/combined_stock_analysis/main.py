"""scripts._utils.combined_stock_analysis.main — 主流程编排逻辑。

从 scripts/combined_stock_analysis.py 拆出，供 shim 的 main() 调用。
纯计算与对外调用在此集中；可被测试替换的依赖（collect_source_sets、
identify_market_state、analyze_candidates、ai_verify、push_feishu、
attach_kronos、attach_backtest）作为关键字参数注入，由 shim 传入其
模块级（可被 patch.object 替换）绑定，保持 monkeypatch 契约。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from loguru import logger

from scripts._utils import load_metadata_index
from scripts._utils.combined_stock_analysis.details import load_analyzed_details
from scripts._utils.combined_stock_analysis.helpers import _serialize_risk_alert
from scripts._utils.combined_stock_analysis.payload import _build_out_payload
from scripts.combined_stock_cards import _build_combined_card, _llm_view, _push_per_stock
from scripts.combined_stock_collect import _SOURCE_LABELS, normalize_source_sets
from scripts.combined_stock_intersect import build_intersection
from scripts.combined_stock_models import StockCandidate
from trade_krono_cli.cli_commands.core import _load_env  # noqa: PLC0415
from trade_krono_cli.config import get_settings
from trade_krono_cli.factor_clusters import (
    build_resonance_result,
    filter_by_resonance,
    get_cluster_weights,
)
from trade_krono_cli.market_state import MarketState, MarketStateResult
from trade_krono_cli.research_db import get_research  # noqa: PLC0415
from trade_krono_cli.risk_manager import SignalType, assess_signal_risk


def run(
    args: argparse.Namespace,
    *,
    collect_source_sets: Callable[[str], dict[str, set[str]]],
    identify_market_state: Callable[[], MarketStateResult],
    analyze_candidates: Callable[[list[StockCandidate], str, int], list[StockCandidate]],
    ai_verify: Callable[[list[dict[str, Any]], str], dict[str, Any]],
    push_feishu: Callable[..., bool],
    attach_kronos: Callable[[list[StockCandidate], str], int],
    attach_backtest: Callable[[list[StockCandidate], str, int, int], int],
) -> None:
    """主流程：多因子共振分析 → 技术分析 → 风控评估 → AI 核实 → 飞书推送。

    该函数不直接引用 shim 模块级名称，全部依赖通过参数注入，以便 shim
    将可被 patch.object 替换的绑定传入，保持 monkeypatch 契约。
    """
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
        "strict": results_dir / f"strict_screen_{dc}.txt",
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
        if getattr(args, "strict", 0):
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
    # 确保 min_sources 最小值为 1，避免 filter_mode="legacy" 时因参数为 0 产生空结果
    effective_legacy_min_sources = args.min_sources if args.min_sources and args.min_sources > 0 else 1
    legacy_filtered: list[dict[str, Any]] = []
    legacy_cands = build_intersection(source_sets, effective_legacy_min_sources)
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
        f"传统交集过滤（最少 {effective_legacy_min_sources} 条线）：{len(legacy_filtered)} 只通过"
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
        from scripts.a_stock_screen.screener import screen_a_stock_candidates  # noqa: PLC0415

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


__all__ = [
    "run",
]
