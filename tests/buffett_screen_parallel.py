#!/usr/bin/env python3
"""同花顺巴菲特六闸门筛选器 — 并行加速版（curl 子进程，彻底避免连接池卡死）

闸门规则：
  ① 便宜：PE_TTM < 16 且 PB < 3
  ② 好生意：ROE > 15% 且 扣非ROE > 12%
  ③ 财务稳健：资产负债率 < 50%
  ④ 利润是真：经营现金流净额 > 0
  ⑤ 能持续：3年净利CAGR > 0
  ⑥ 安全边际：个股无 PE 历史分位接口，标注为未知
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# 确保项目根目录在 sys.path 中，使 `from tests.xxx` 能正常工作
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._utils import check_data_freshness, is_bse_or_hk
from tests.buffett_cache import (
    cache_clean,
    init_cache,
    load_all_cache,
    save_cache_to_db,
)
from tests.buffett_screening import (
    _CONCURRENCY,
    AiVerificationResult,
    StockMetrics,
    batch_valuations,
    get_all_stocks,
    run_ai_verification,
    run_screening,
    write_result_file,
)
from trade_krono_cli.cli_commands._core_helpers import _load_env


def _push_feishu_buffett(result_file: str, ai_summary: str = "") -> None:
    """统一调用 feishu_cli.py 推送巴菲特筛选结果。

    Parameters
    ----------
    result_file : str
        筛选结果文件路径
    ai_summary : str
        AI 核实摘要文本
    """

    args: list[str] = [
        sys.executable,
        "scripts/feishu_cli.py",
        "buffett",
        "--result-file",
        result_file,
    ]
    if ai_summary.strip():
        args += ["--ai-summary", ai_summary]
    if os.getenv("BUFFETT_NO_PUSH", "").strip():
        print("  ⏭️  BUFFETT_NO_PUSH 已设置，跳过飞书推送", flush=True)
        return
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=20)  # noqa: S603
        if result.returncode == 0:
            print("飞书推送成功", flush=True)
        else:
            print(f"飞书推送失败：{result.stderr.strip()}", flush=True)
    except Exception as e:
        print(f"飞书通知异常（不影响结果）：{e}", flush=True)


def _write_dynamic_whitelist(results_pass: list[StockMetrics]) -> None:
    """将本次通过筛选的股票代码写入动态白名单文件（覆盖旧内容）。

    Parameters
    ----------
    results_pass : list[StockMetrics]
        通过五闸门的筛选结果列表
    """
    whitelist_path = Path("outputs/results/buffett_dynamic_whitelist.txt")
    whitelist_path.parent.mkdir(parents=True, exist_ok=True)
    # 排除北交所股票（920 开头的裸代码或 bj. 前缀）
    codes = [r.ticker for r in results_pass if r.ticker and not is_bse_or_hk(r.ticker)]
    whitelist_path.write_text(",".join(codes), encoding="utf-8")
    print(f"动态白名单已更新：{len(codes)} 只 → {whitelist_path}", flush=True)


def _save_ai_result(ai_result: AiVerificationResult, result_txt_path: str) -> None:
    """将 AI 核实结果写入 JSON 文件，并追加摘要到文本结果文件末尾。

    Parameters
    ----------
    ai_result : AiVerificationResult
        run_ai_verification 返回的分析结果
    result_txt_path : str
        原始文本结果文件路径，AI 摘要将追加在此文件末尾
    """
    results_dir = Path(result_txt_path).parent
    results_dir.mkdir(parents=True, exist_ok=True)
    # The txt file is named "buffett_screen_{YYYYMMDD}.txt", so its stem already
    # carries the "buffett_screen_" prefix. Strip that exact prefix to recover the
    # bare date (YYYYMMDD), then build the clean JSON name (matches
    # scripts/buffett_daily.py: f"buffett_screen_{date_str}_ai.json").
    stem = Path(result_txt_path).stem
    date_str = stem[len("buffett_screen_"):] if stem.startswith("buffett_screen_") else stem
    json_path = results_dir / f"buffett_screen_{date_str}_ai.json"

    # 写入 JSON（完整数据，供后续查阅）
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(ai_result.__dict__, f, ensure_ascii=False, indent=2)
    print(f"  AI 核实结果已保存：{json_path}", flush=True)

    # 追加摘要到文本结果文件末尾
    summary = ai_result.full_summary_text.strip()
    if summary:
        with open(result_txt_path, "a", encoding="utf-8") as f:
            f.write(f"\n{'=' * 60}\n")
            f.write(f"🤖 AI 核实分析（agnes-3.0-flash）— {ai_result.date}\n")
            f.write(f"{'=' * 60}\n\n")
            f.write(summary)
            f.write("\n")
        print(f"  AI 摘要已追加至：{result_txt_path}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="同花顺巴菲特六闸门筛选器 — 并行加速版")
    parser.add_argument("--push", type=int, default=1, help="飞书推送：1=是 0=否，默认 1")
    args = parser.parse_args()

    # 前置：加载 .env 环境变量（LLM API Key 等）
    _load_env()

    if (
        not os.getenv("HITHINK_FINANCE_API_KEY", "").strip()
        and not os.getenv("FUYAO_API_KEY", "").strip()
    ):
        print("ERROR: HITHINK_FINANCE_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    # 前置：检查缓存数据新鲜度
    print(f"[数据检查] {check_data_freshness(print)}", flush=True)

    # 初始化缓存
    conn = init_cache()
    cleaned = cache_clean(conn)
    if cleaned > 0:
        print(f"缓存清理：清除 {cleaned} 条过期记录", flush=True)

    # 加载所有缓存到内存
    cache = load_all_cache(conn)
    print(
        f"缓存加载：估值 {len(cache.get('valuations', {}))}，财务 {len(cache.get('financials', {}))}",
        flush=True,
    )

    try:
        # 1. 获取全量 A 股列表
        print("步骤 1/5：获取股票列表...", flush=True)
        t0 = time.time()
        stocks = get_all_stocks(conn)
        elapsed = time.time() - t0
        print(f"  获取 {len(stocks)} 只股票（{elapsed:.1f}s）", flush=True)

        if not stocks:
            print("ERROR: 无法获取股票列表", file=sys.stderr)
            sys.exit(1)

        filtered: list[dict] = []
        for s in stocks:
            name = s.get("name", "")
            code = s.get("ticker", "")
            if any(kw in name for kw in ("ST", "*ST", "N", "C")):
                continue
            if code.startswith(("000", "399")):
                continue
            # 排除北交所股票（920 开头的裸代码，如 920001）
            if is_bse_or_hk(code):
                continue
            filtered.append(s)
        print(f"  过滤后 {len(filtered)} 只（排除ST/次新）", flush=True)

        # 2. 批量获取估值快照
        print("步骤 2/5：获取估值数据...", flush=True)
        t0 = time.time()
        thscodes = [s["thscode"] for s in filtered]
        vals, val_new_entries = batch_valuations(thscodes, conn, cache)
        cache["valuations"].update(val_new_entries)
        elapsed = time.time() - t0
        hit = sum(1 for k in thscodes if f"val_{k}" in cache.get("valuations", {}))
        miss = len(thscodes) - hit
        print(
            f"  获取 {len(vals)} 只估值（{elapsed:.1f}s，缓存命中 {hit}，请求 {miss}）", flush=True
        )

        # 3. 并行筛选
        print("步骤 3/5：并行筛选...", flush=True)
        results_pass, results_fail, skipped_no_val, elapsed = run_screening(
            filtered, vals, conn, cache, concurrency=_CONCURRENCY
        )

        # 4. 写入结果文件
        date_str = datetime.now().strftime("%Y%m%d")
        out_path = f"outputs/results/buffett_screen_{date_str}.txt"
        write_result_file(out_path, results_pass, results_fail)

        # 4b. 生成动态白名单（清除旧内容，只保留本次通过者）
        _write_dynamic_whitelist(results_pass)

        # 5. AI 核实与分析
        print("步骤 4/5：AI 核实...", flush=True)
        ai_result = run_ai_verification(results_pass, results_fail, len(filtered), date_str)
        _save_ai_result(ai_result, out_path)
        ai_summary = ai_result.full_summary_text
        if ai_summary:
            print(f"  AI 核实完成：{ai_result.analysis_summary}", flush=True)
        else:
            print("  AI 核实：未执行（LLM 未配置或调用失败）", flush=True)

        # 6. 保存缓存到数据库
        saved = save_cache_to_db(conn, cache)
        print(f"缓存已保存：{saved} 条新记录", flush=True)

        # 7. 推送飞书通知（含 AI 分析摘要）
        if args.push:
            _push_feishu_buffett(out_path, ai_summary=ai_summary)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
