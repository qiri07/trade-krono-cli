"""scripts._utils.buffett_daily.runner — 巴菲特筛选 + 技术分析主流程编排。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from loguru import logger

from scripts.daily_analysis import analyze_stock
from trade_krono_cli.cli_commands._core_helpers import _load_env
from trade_krono_cli.config import get_settings  # noqa: PLC0415

from .parsing import _normalize_ticker, _parse_passing_stocks, _parse_total_screened
from .push import _push_final_summary, _push_stock_analysis
from .screening import _run_full_screen
from .whitelist import _write_dynamic_whitelist_from_codes


def run(
    buffett_result_file: str | None = None,
    date_str: str | None = None,
    skip_screen: bool = False,
) -> None:
    """执行巴菲特筛选 + 逐只技术分析与飞书推送。

    Parameters
    ----------
    buffett_result_file : str | None
        筛选结果文件路径（含日期后缀），为 None 时自动推断。
    date_str : str | None
        分析日期 YYYY-MM-DD，默认今天。
    skip_screen : bool
        是否跳过筛选步骤（直接使用已有结果文件）。
    """
    _load_env()

    today = date_str or datetime.now().strftime("%Y-%m-%d")
    date_compact = today.replace("-", "")
    result_file = str(
        Path(get_settings().results_dir) / f"buffett_screen_{date_compact}.txt"
    )

    logger.info(f"🎯 开始巴菲特筛选 + 技术面逐只分析  日期={today}")

    # 用于存放筛选结果，供 combined 汇总复用
    results_pass: list = []
    results_fail: list = []

    # ── Step 1: 筛选 ───────────────────────────────────────────────────────
    if skip_screen and buffett_result_file:
        logger.info("📋 步骤 1/4：跳过筛选，使用指定结果文件...")
        result_file = buffett_result_file
    elif skip_screen:
        logger.info("📋 步骤 1/4：跳过筛选，使用今日结果文件...")
    else:
        # 运行完整筛选流程，复用结果供后续步骤
        logger.info("📋 步骤 1/4：运行巴菲特六闸门并行筛选...")
        checkpoint_path = str(
            Path(get_settings().results_dir)
            / f"buffett_checkpoint_{today.replace('-', '')}.json"
        )
        results_pass, results_fail, skipped_no_val, total_filtered, elapsed = _run_full_screen(
            result_file, today, checkpoint_path
        )
        logger.info(f"✅ 巴菲特筛选完成（{elapsed:.1f}s），结果文件: {result_file}")

    # ── Step 2: 解析通过股票 + 写入动态白名单 ──────────────────────────────
    passing = _parse_passing_stocks(Path(result_file))
    total_screened = _parse_total_screened(Path(result_file)) or 4966
    logger.info(f"📈 筛选通过 {len(passing)} 只股票（总样本 {total_screened} 只）")

    # 写入动态白名单
    if passing:
        pass_codes = [p[0] for p in passing]
        _write_dynamic_whitelist_from_codes(pass_codes)

    # ── Step 3: 推送筛选汇总至飞书 ─────────────────────────────────────────
    logger.info("📋 步骤 2/3：推送飞书筛选汇总...")
    from scripts.feishu_utils import push_feishu as _push_via_feishu_cli  # noqa: PLC0415

    _push_via_feishu_cli(
        "buffett",
        result_file=result_file,
        ai_summary="",
    )

    # ── Step 4: 逐只技术分析 + 实时推送 ────────────────────────────────────
    if not passing:
        logger.info("⚠️ 无通过股票，跳过逐只分析")
        return

    logger.info(f"📋 步骤 4/4：逐只技术分析（{len(passing)} 只）...")
    results: list[dict] = []
    ok_count = 0
    fail_count = 0

    for ticker_code, name in passing:
        ticker = _normalize_ticker(ticker_code)
        result = analyze_stock(ticker, end_date=today)
        result["name"] = name
        results.append(result)

        status_emoji = "✅" if result["status"] == "ok" else "⚠️"
        logger.info(
            f"  {status_emoji} {ticker} {name}: "
            f"分数={result['score']} 趋势={result['trend']} 均线={result['ma_signal']}"
        )

        if result["status"] == "ok":
            _push_stock_analysis(ticker_code, name, result, today)
            ok_count += 1
        else:
            fail_count += 1
            logger.warning(f"  ⚠️ {ticker} {name} 无数据，跳过推送")

    # ── Step 5: 最终汇总推送 ──────────────────────────────────────────────
    _push_final_summary(results, passing, today, ok_count, fail_count)
