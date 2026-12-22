#!/usr/bin/env python3
"""严格筛选 - 严格盈利与健康度筛选。

筛选条件（按现有数据可用性实现）：
  1. PE > 0 且 PE < 30
  2. 自由现金流代理： operating_cashflow_3y_sum_positive 为 True
  3. 资产负债率 < 70% (debt_to_asset)
  4. 分红股息率 >= 4% (dividend_yield)
※ 注：毛利率>=20% 因字段在现有模型中未持久化，本脚本已跳过该条件，
  后续可通过 akshare stock_yjbb_em 获取毛利率并补入字段。

用法：
  uv run python scripts/strict_screen.py

输出：
  - 打印通过筛选的股票数量和详情
  - 输出的 ticker 列表可作为 downstream step（如 combined）的输入
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from loguru import logger

# ── 项目路径 ───────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))  # noqa: PLC0415

from scripts._utils import expected_trading_day  # noqa: E402
from scripts.feishu_utils import load_config, send_notification  # noqa: E402
from scripts.universe.snapshot import load_universe  # noqa: E402

# ── 常量 ──────────────────────────────────────────────────────────────
MIN_PE = 0.0              # PE 下界（含），PE <= 0 被剔除
MAX_PE = 30.0             # PE 上界
MAX_DEBT_TO_ASSET = 70.0  # 资产负债率上限（%）
MIN_DIVIDEND_YIELD = 4.0  # 分红股息率下限（%）
MIN_ROE = 8.0             # ROE 下限（%）
MIN_CFO_PROFIT_RATIO = 0.8  # 经营现金流/净利润 最小比率
MIN_DIVIDEND_YEARS = 3    # 连续分红年限
CASHFLOW_POSITIVE = True  # 现金流为正标志


def _safe_float(val: Any) -> float | None:
    """安全转 float，None / 非数字返回 None。"""
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def main() -> int:
    date_str = expected_trading_day()
    snapshot = load_universe(date_str)
    from trade_krono_cli.config import get_settings  # noqa: PLC0415
    results_dir = Path(get_settings().results_dir)

    if snapshot is None or "metrics" not in snapshot:
        logger.warning("⚠️  未加载到股票池快照，直接返回")
        return 0

    metrics: dict[str, dict[str, Any]] = snapshot.get("metrics", {})
    tickers: list[str] = snapshot.get("universe", [])

    if not tickers:
        logger.info("ℹ️  股票池为空，无可筛选股票")
        return 0

    passed: list[dict[str, Any]] = []
    rejected: dict[str, int] = {"pe_range": 0, "debt_high": 0, "div_low": 0, "cashflow_neg": 0}

    for ticker in tickers:
        m = metrics.get(ticker, {})
        reasons: list[str] = []

        # 1. PE > 0 且 PE < 30
        pe = _safe_float(m.get("pe_ttm"))
        if pe is None or pe <= MIN_PE or pe >= MAX_PE:
            reasons.append("pe_range")
            rejected["pe_range"] += 1
            continue

        # 2. 现金流为正（使用 operating_cashflow_3y_sum_positive 作为代理）
        cashflow_ok = m.get("operating_cashflow_3y_sum_positive") is True
        if not cashflow_ok:
            reasons.append("cashflow_neg")
            rejected["cashflow_neg"] += 1
            continue

        # 3. 资产负债率 < 70%
        debt = _safe_float(m.get("debt_to_asset"))
        if debt is None or debt >= MAX_DEBT_TO_ASSET:
            reasons.append("debt_high")
            rejected["debt_high"] += 1
            continue

        # 4. 分红股息率 >= 4%
        div_yield = _safe_float(m.get("dividend_yield"))
        if div_yield is None or div_yield < MIN_DIVIDEND_YIELD:
            reasons.append("div_low")
            rejected["div_low"] += 1
            continue

        # 5. ROE >= 8%
        roe = _safe_float(m.get("roe_median_5y_10y"))
        if roe is None or roe < MIN_ROE:
            reasons.append("roe_low")
            rejected["roe_low"] += 1
            continue

        # 6. 经营现金流/净利润 >= 0.8
        cfo = m.get("operating_cashflow_3y_sum_positive")
        net_profit = _safe_float(m.get("net_profit"))
        if cfo is None or cfo is not True or net_profit is None or net_profit <= 0:
            cashflow_profit_ok = False
        else:
            cashflow_profit_ok = (float(cfo) / net_profit) >= MIN_CFO_PROFIT_RATIO
        if not cashflow_profit_ok:
            reasons.append("cfo_profit_ratio")
            rejected["cfo_profit_ratio"] += 1
            continue

        # 7. 连续分红年限 >= 3 年
        div_consec = m.get("dividend_3y_consecutive")
        if div_consec is not True:
            reasons.append("div_low_consecutive")
            rejected["div_low_consecutive"] += 1
            continue

        # 通过所有条件
        # 注：毛利率>=20% 因字段未持久化，此处已放行（后续可补全）
        passed.append(
            {
                "ticker": ticker,
                "pe_ttm": pe,
                "debt_to_asset": debt,
                "dividend_yield": div_yield,
                "roe_median_5y_10y": roe,
                "cfo_profit_ratio": (float(m.get("operating_cashflow_3y_sum_positive", 0)) / net_profit) if net_profit else 0,
                "dividend_3y_consecutive": div_consec,
                "operating_cashflow_3y_sum_positive": m.get("operating_cashflow_3y_sum_positive"),
            }
        )

    # ── 输出结果 ────────────────────────────────────────────────────
    logger.info(f"🔍 严格筛选：{len(tickers)} 候选 → {len(passed)} 通过")
    for r, n in sorted(rejected.items(), key=lambda x: -x[1]):
        if n:
            logger.info(f"    · {r}: {n} 只")

    logger.info("✅ 通过严格筛选的股票：")
    for p in passed:
        pe_str = f"{p['pe_ttm']:.2f}" if p["pe_ttm"] is not None else "N/A"
        debt_str = f"{p['debt_to_asset']:.1f}" if p["debt_to_asset"] is not None else "N/A"
        div_str = f"{p['dividend_yield']:.1f}%" if p["dividend_yield"] is not None else "N/A"
        roe_str = f"{p['roe_median_5y_10y']:.2f}" if p.get("roe_median_5y_10y") is not None else "N/A"
        cfo_pr_str = f"{p.get('cfo_profit_ratio', 0):.2f}" if p.get("cfo_profit_ratio") is not None else "N/A"
        div_consec_str = "是" if p.get("dividend_3y_consecutive") else "否"
        logger.info(
            f"  {p['ticker']} | PE={pe_str} | 负债率={debt_str} | 股息率={div_str} | "
            f"ROE={roe_str} | CFO/Net={cfo_pr_str} | 分红连续={div_consec_str} | "
            f"CFO_3y>0={p['operating_cashflow_3y_sum_positive']}"
        )

    # 将通过名单写入环境变量，供 downstream step 消费
    if passed:
        ticker_list = " ".join(p["ticker"] for p in passed)
        os.environ["STRICT_SCREEN_TICKERS"] = ticker_list
        logger.info(f"📤 设置环境变量 STRICT_SCREEN_TICKERS={ticker_list}")

    # ── 写入结果文件（供 combined 步骤读取）──────────────────────────
    dc = date_str.replace("-", "")
    result_file = results_dir / f"strict_screen_{dc}.txt"
    lines: list[str] = []
    lines.append(f"🔍 严格筛选：{len(tickers)} 候选 → {len(passed)} 通过")
    for r, n in sorted(rejected.items(), key=lambda x: -x[1]):
        if n:
            lines.append(f"    · {r}: {n} 只")
    lines.append("")
    lines.append("✅ 通过严格筛选的股票：")
    for p in passed:
        pe_str = f"{p['pe_ttm']:.2f}" if p["pe_ttm"] is not None else "N/A"
        debt_str = f"{p['debt_to_asset']:.1f}" if p["debt_to_asset"] is not None else "N/A"
        div_str = f"{p['dividend_yield']:.1f}%" if p["dividend_yield"] is not None else "N/A"
        roe_str = f"{p.get('roe_median_5y_10y', 0):.2f}" if p.get("roe_median_5y_10y") is not None else "N/A"
        cfo_pr_str = f"{p.get('cfo_profit_ratio', 0):.2f}" if p.get("cfo_profit_ratio") is not None else "N/A"
        div_consec_str = "是" if p.get("dividend_3y_consecutive") else "否"
        lines.append(
            f"  {p['ticker']} | PE={pe_str} | 负债率={debt_str} | 股息率={div_str} | "
            f"ROE={roe_str} | CFO/Net={cfo_pr_str} | 分红连续={div_consec_str} | "
            f"CFO_3y>0={p['operating_cashflow_3y_sum_positive']}"
        )
    result_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info(f"💾 结果已保存: {result_file}")

    # ── 飞书推送 ────────────────────────────────────────────────────
    try:
        config = load_config()
        if passed:
            content_lines = [
                f"📊 {date_str} 严格筛选：{len(tickers)} 候选 → {len(passed)} 通过",
                "",
            ]
            for r, n in sorted(rejected.items(), key=lambda x: -x[1]):
                if n:
                    content_lines.append(f"  · {r}: {n} 只")
            content_lines.append("")
            content_lines.append("✅ 通过严格筛选的股票：")
            for p in passed:
                pe_str = f"{p['pe_ttm']:.2f}" if p["pe_ttm"] is not None else "N/A"
                debt_str = f"{p['debt_to_asset']:.1f}" if p["debt_to_asset"] is not None else "N/A"
                div_str = f"{p['dividend_yield']:.1f}%" if p["dividend_yield"] is not None else "N/A"
                content_lines.append(
                    f"  • {p['ticker']} | PE={pe_str} | 负债率={debt_str} | 股息率={div_str}"
                )
            content = "\n".join(content_lines)
        else:
            content = (
                f"📊 {date_str} 严格筛选：{len(tickers)} 候选 → 0 通过\n"
                f"没有股票同时满足 PE(0-30)、负债率<70%、股息率≥4%、现金流3年为正条件"
            )
        ok = send_notification(
            mode="text",
            config=config,
            content=content,
            title=f"🔍 {date_str} 严格筛选结果",
        )
        logger.info(f"{'✅' if ok else '❌'} 飞书推送{'成功' if ok else '失败'}")
    except Exception as e:
        logger.warning(f"飞书推送失败（不影响主流程）: {e}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
