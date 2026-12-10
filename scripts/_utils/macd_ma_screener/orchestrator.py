"""scripts._utils.macd_ma_screener.orchestrator — MACD+均线筛选总编排。"""

from __future__ import annotations

from datetime import datetime

from loguru import logger

from scripts._utils import (
    PE_MAX_TECH,
    check_data_freshness,
    fetch_hk_pe_snapshot,
    fetch_pe_snapshot,
    get_cache_db_path,
)
from scripts.universe_filter import consume_universe

from .market_cap import apply_market_cap_filter, load_market_cap
from .metadata import _load_local_metadata
from .names import _fetch_all_stock_names
from .output import _push_feishu, _write_result
from .quarters import _recent_quarters
from .scan import _scan_all


def run(
    date_str: str | None = None,
    push: int = 1,
    min_cap_yi: float = 50.0,
    top_n: int = 0,
) -> list[dict[str, object]]:
    """执行 MACD+均线筛选。返回通过全部条件的结果列表。"""
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    logger.info("=" * 60)
    logger.info(f"MACD+均线 A 股筛选器启动  日期={date_str}")
    logger.info(f"  条件：MA5>MA13 + MACD DIF>0 + 剔ST + 市值≥{min_cap_yi:.0f}亿 + PE∈(0,30)")
    logger.info("=" * 60)

    # 数据检查
    logger.info(f"[数据检查] {check_data_freshness(logger.info)}")

    db_path = get_cache_db_path()
    quarters = _recent_quarters(date_str)

    # 本地 metadata（ST 标记 + PE）
    meta, pe_local = _load_local_metadata()
    st_set = {
        k
        for k, v in meta.items()
        if isinstance(v, dict) and v.get("is_st")
    }

    # 名称映射：baostock 全表（一次拉取，避免逐只查询）
    name_map = _fetch_all_stock_names(date_str)
    if not name_map:
        # 降级：用 metadata 里的名称
        for k, v in meta.items():
            if isinstance(v, dict) and v.get("name"):
                name_map[k.split(".")[-1]] = str(v["name"])
        logger.info("名称映射降级使用 metadata 名称")

    # 技术面扫描（按 date_str 截断 K 线，保证判定基于 --date 而非缓存最后日期）
    candidates, skipped = _scan_all(db_path, st_set, name_map, date_str)
    logger.info(f"📊 技术面通过 {len(candidates)} 只，剔除明细：{skipped}")

    # ── 前置统一股票池过滤（ST/北交所/ETF/次新/停牌/低价/低流动性/市值） ──
    cand_tickers = [str(r["ticker"]) for r in candidates]
    cand_tickers = consume_universe(cand_tickers, date_str, label="MACD+均线")
    cand_set = set(cand_tickers)
    candidates = [r for r in candidates if str(r["ticker"]) in cand_set]
    if not candidates:
        logger.warning("⚠️  前置股票池过滤后无剩余标的，直接退出")
        _write_result(date_str, [], top_n)
        return []

    # 名称补全（结果里的 name 若空则补）
    for r in candidates:
        if not r.get("name"):
            r["name"] = name_map.get(str(r["ticker"]).split(".")[-1], "")

    # ── 港股 PE 补充：从腾讯行情 API 批量获取 ──
    hk_tickers = [str(r["ticker"]) for r in candidates if r.get("is_hk") and r.get("pe_ttm") is None]
    if hk_tickers:
        logger.info(f"📊 港股 PE 获取：{len(hk_tickers)} 只需要从腾讯 API 补充...")
        hk_pe_map = fetch_hk_pe_snapshot(hk_tickers)
        hk_filled = 0
        for r in candidates:
            if r.get("is_hk") and r.get("pe_ttm") is None:
                code6 = str(r["ticker"]).split(".")[1]
                info = hk_pe_map.get(code6)
                if info and info.get("pe") is not None:
                    r["pe_ttm"] = round(info["pe"], 2)
                    if not r.get("name"):
                        r["name"] = info.get("name", "")
                    hk_filled += 1
        logger.info(
            f"  港股 PE 回退完成: 补充 {hk_filled}/{len(hk_tickers)} 只，"
            f"剩余缺失 {len(hk_tickers) - hk_filled} 只"
        )

    # PE 过滤：本地 metadata 优先，缺失走 Fuyao 批量补
    missing_pe = [str(r["ticker"]) for r in candidates if str(r["ticker"]) not in pe_local]
    pe_extra: dict[str, dict] = {}
    if missing_pe:
        logger.info(f"📊 本地 PE 缺失 {len(missing_pe)} 只，Fuyao API 批量补充...")
        pe_extra = fetch_pe_snapshot(missing_pe)
        logger.info(f"  PE 补充 {len(pe_extra)}/{len(missing_pe)} 只")
    for r in candidates:
        # HK 股票的 PE 已通过腾讯 API 补充，不再被本地/Fuyao 覆盖为 None
        if r.get("pe_ttm") is not None:
            continue
        ticker_str = str(r.get("ticker", ""))
        bare = ticker_str.split(".")[-1]
        entry = pe_extra.get(bare, {})
        r["pe_ttm"] = pe_local.get(ticker_str, entry.get("pe") if entry else None)

    # PE ∈ (0, 30)：PE 缺失时不剔除（与 double_ma_golden_cross 一致，避免 metadata 缺失导致全军覆没）
    pe_kept: list[dict[str, object]] = []
    removed_pe = 0
    for r in candidates:
        pe = r.get("pe_ttm")
        if isinstance(pe, (int, float)) and (pe <= 0 or pe >= PE_MAX_TECH):
            removed_pe += 1
            continue
        pe_kept.append(r)
    logger.info(f"📊 PE 过滤(0,{PE_MAX_TECH:g})：剔除 {removed_pe} 只，剩余 {len(pe_kept)} 只")

    # 市值估算 + <50亿 剔除
    if pe_kept:
        load_market_cap(pe_kept, db_path, quarters)
        cap_kept, cap_removed = apply_market_cap_filter(pe_kept, min_cap_yi)
        logger.info(f"📊 市值过滤(≥{min_cap_yi:.0f}亿)：剔除 {cap_removed} 只，剩余 {len(cap_kept)} 只")
    else:
        cap_kept, cap_removed = [], 0

    results = cap_kept

    def _pe_sort_key(item: dict[str, object]) -> float:
        pe = item.get("pe_ttm")
        return float(pe) if isinstance(pe, (int, float)) else 999.0

    results.sort(key=_pe_sort_key)
    if top_n > 0:
        results = results[:top_n]

    _write_result(date_str, results, top_n)
    logger.info(f"✅ 筛选完成：{len(results)} 只通过全部条件")

    # 飞书汇总推送
    if push and results:
        _push_feishu(date_str, results, skipped, cap_removed, removed_pe)
    elif push and not results:
        logger.info("无结果，跳过飞书推送")
    return results
