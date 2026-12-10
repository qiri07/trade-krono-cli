"""scripts._utils.macd_ma_screener.output — 结果落盘与飞书推送。"""

from __future__ import annotations

from loguru import logger

from .constants import _RESULTS


def _write_result(
    date_str: str, results: list[dict[str, object]], top_n: int
) -> None:
    """结果写 JSON 落盘（第 9 步 combined_stock_analysis 读取的来源文件）。"""
    date_compact = date_str.replace("-", "")
    out = _RESULTS / f"macd_ma_screener_{date_compact}.json"
    _RESULTS.mkdir(parents=True, exist_ok=True)
    import json

    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"💾 结果已保存: {out}")


def _push_feishu(
    date_str: str,
    results: list[dict[str, object]],
    skipped: dict[str, int],
    cap_removed: int,
    pe_removed: int,
) -> None:
    """飞书汇总推送。"""
    from scripts.feishu_utils import push_feishu

    lines = [f"📈 **{date_str} MACD+均线选股**\n"]
    lines.append(f"共 **{len(results)}** 只符合条件（MA5>MA13 + MACD>0 + 非ST + 市值≥50亿 + PE∈(0,30)）")
    lines.append("")
    for r in results[:30]:
        cap = r.get("market_cap")
        cap_str = f"{cap:.0f}亿" if isinstance(cap, (int, float)) else "N/A"
        lines.append(
            f"  {str(r.get('ticker', ''))} {str(r.get('name', ''))[:8]:<8} "
            f"PE={r.get('pe_ttm')} 市值={cap_str} MACD={r.get('macd')}"
        )
    if len(results) > 30:
        lines.append(f"  ... 共 {len(results)} 只")
    ok = push_feishu("text", content="\n".join(lines), title=f"{date_str} MACD+均线选股")
    logger.info(f"{'✅' if ok else '❌'} 飞书汇总推送{'成功' if ok else '失败'}")
