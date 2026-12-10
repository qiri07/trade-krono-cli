"""scripts.a_stock_screen.fivemust.orchestrator — 五必筛选总编排。"""

from __future__ import annotations

import json

from loguru import logger

from scripts._utils import (
    get_cache_db_path,
    get_sqlite_conn,
    normalize_ticker_key,
    strip_ticker_prefix,
)

from .conditions import (
    _compute_turnover_and_cap,
    _eval_cond1_history_low,
    _eval_cond2_bottom_solid,
    _eval_cond3_performance,
    _eval_cond4_concentration,
    _eval_cond4_concentration_from_holder,
    _eval_cond5_breakout,
)
from .constants import BUFFETT_CACHE_DB, FIVEMUST_RULES
from .financial import _load_financial_cfo
from .holder import _fetch_holder_concentration
from .kline import _load_kline_to_date
from .models import FiveMustResult


def screen_five_must(
    codes: list[str],
    date_str: str,
) -> tuple[list[str], dict[str, FiveMustResult]]:
    """对 A股 候选做「五必」筛选。

    全部数据来自本地缓存（kline_cache、share_cap_cache、buffett_cache.db），
    不调用任何外部接口。本地缺失的数据不强制补齐，仅标记为未通过。

    Parameters
    ----------
    codes : list[str]
        6 位裸代码列表（如 ["600519", "000858"]）。
    date_str : str
        分析日期 YYYY-MM-DD。

    Returns
    -------
    (passed_codes, details)
        passed_codes: 通过全部 5 条的 6 位代码列表
        details: {code: FiveMustResult} 每只股票的筛选详情
    """
    # 本地数据优先（kline_cache、share_cap_cache、buffett_cache.db）；
    # 本地缺失的换手率数据，从 akshare 股东户数接口补漏（单次全量获取，
    # 仅用于本次运行的条件4判定）。
    results: dict[str, FiveMustResult] = {}
    conn = get_sqlite_conn(get_cache_db_path())
    conn_b = get_sqlite_conn(str(BUFFETT_CACHE_DB))
    # 加载股票名称映射（从 cache_valuations 表）
    name_map: dict[str, str] = {}
    try:
        name_rows = conn_b.execute(
            "SELECT key, data FROM cache_valuations"
        ).fetchall()
        for key, data in name_rows:
            try:
                val_data = json.loads(data) if isinstance(data, str) else data
                if isinstance(val_data, dict) and val_data.get("name"):
                    # key 格式: val_600000.SH
                    bare_code = key.replace("val_", "").replace(".SH", "").replace(".SZ", "")
                    name_map[bare_code] = val_data["name"]
            except (json.JSONDecodeError, TypeError):
                continue
    except Exception as e:
        logger.warning(f"加载股票名称映射失败，名称映射可能不完整: {e}")
    # 需接口补漏的股票代码（本地无换手率数据）
    need_holder: list[str] = []
    try:
        for code in codes:
            ticker = normalize_ticker_key(code)
            bare = strip_ticker_prefix(ticker)
            result = FiveMustResult(code=code, name=name_map.get(bare, ""))

            df = _load_kline_to_date(ticker, date_str)

            # 条件 1：历史低位
            ok1, reason1, pct = _eval_cond1_history_low(df, date_str, FIVEMUST_RULES)
            result.cond1_history_low = ok1
            result.cond1_reason = reason1
            result.price_percentile = pct

            # 条件 2：底部扎实
            ok2, reason2, vol, ret5 = _eval_cond2_bottom_solid(df, FIVEMUST_RULES)
            result.cond2_bottom_solid = ok2
            result.cond2_reason = reason2
            result.volatility_20d = vol
            result.return_5d = ret5

            if df is not None and not df.empty and "close" in df.columns:
                result.close = float(df["close"].iloc[-1])

            # 条件 3：业绩优秀（buffett_cache）
            fin_latest, cfo = _load_financial_cfo(conn_b, bare)
            ok3, reason3, roe, roe_excl, net_profit_ttm, cfo_val = _eval_cond3_performance(
                fin_latest, cfo
            )
            result.cond3_performance = ok3
            result.cond3_reason = reason3
            result.roe = roe
            result.roe_excl = roe_excl
            result.net_profit_ttm = net_profit_ttm
            result.operating_cash_flow = cfo_val

            # 条件 4：筹码集中（优先本地换手率，缺失时 akshare 接口补漏）
            turnover_20d, market_cap_yi, share_cap_wan = _compute_turnover_and_cap(
                conn, bare, df
            )
            if turnover_20d is not None:
                ok4, reason4, turnover_rate = _eval_cond4_concentration(turnover_20d)
                result.cond4_concentration = ok4
                result.cond4_reason = reason4
                result.turnover_rate_20d = turnover_rate
                result.market_cap_yi = market_cap_yi
                result.share_cap_wan = share_cap_wan
            else:
                # 本地无换手率数据，标记需接口补漏
                need_holder.append(bare)
                result.turnover_rate_20d = None
                result.market_cap_yi = market_cap_yi
                result.share_cap_wan = share_cap_wan

            # 条件 5：日K多头排列且向上突破
            ok5, reason5, ma5, ma13, _, _, _ = _eval_cond5_breakout(
                df, FIVEMUST_RULES
            )
            result.cond5_breakout = ok5
            result.cond5_reason = reason5
            result.ma5 = ma5
            result.ma13 = ma13

            results[bare] = result

        # 接口补漏：批量获取股东户数环比
        holder_change_map: dict[str, float | None] = {}
        if need_holder:
            logger.info(f"🔄 条件4接口补漏：{len(need_holder)} 只本地无换手率数据，调用 akshare 股东户数接口")
            holder_change_map = _fetch_holder_concentration(need_holder)
            logger.info(f"🔄 条件4接口补漏完成：返回 {sum(1 for v in holder_change_map.values() if v is not None)} 只有效数据")

        # 应用接口补漏结果到条件4
        for bare in need_holder:
            result = results[bare]
            holder_change = holder_change_map.get(bare)
            ok4, reason4, _ = _eval_cond4_concentration_from_holder(holder_change)
            result.cond4_concentration = ok4
            result.cond4_reason = reason4
            if holder_change is not None:
                result.turnover_rate_20d = holder_change  # 复用字段存储环比变化率
    finally:
        conn_b.close()
        conn.close()

    # 统计通过规则（全部5条）
    passed_codes: list[str] = []
    for code, result in results.items():
        fail_reasons: list[str] = []
        if not result.cond1_history_low and result.cond1_reason:
            fail_reasons.append(result.cond1_reason)
        if not result.cond2_bottom_solid and result.cond2_reason:
            fail_reasons.append(result.cond2_reason)
        if not result.cond3_performance and result.cond3_reason:
            fail_reasons.append(result.cond3_reason)
        if not result.cond4_concentration and result.cond4_reason:
            fail_reasons.append(result.cond4_reason)
        if not result.cond5_breakout and result.cond5_reason:
            fail_reasons.append(result.cond5_reason)
        result.fail_reasons = fail_reasons
        result.pass_count = result.conditions_passed
        result.passed = (
            result.cond1_history_low
            and result.cond2_bottom_solid
            and result.cond3_performance
            and result.cond4_concentration
            and result.cond5_breakout
            and len(fail_reasons) == 0
        )
        if result.passed:
            passed_codes.append(code)

    passed_codes.sort(key=lambda c: len(results[c].fail_reasons))
    logger.info(
        f"五必筛选（全部5条）：候选 {len(codes)} 只，通过 {len(passed_codes)} 只"
    )
    return passed_codes, results
