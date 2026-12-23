"""scripts.universe.financial — 财务与估值指标获取。

职责：
- 腾讯批量实时行情（_fetch_quotes）
- 财务抓取并发度（_financial_workers）
- 单只股票财务指标抓取，缓存优先（_fetch_one_financial）
- 批量并发抓取财务指标（_fetch_financial_metrics）
- 估值历史分位、财务中位数、连续分红等统计辅助
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any  # akshare/行情返回字段类型混杂，Any 为合理

import pandas as pd
from loguru import logger

import trade_krono_cli.bs_session as _bs_session
from trade_krono_cli.bs_session import _ensure_bs_login, query_stock_industry
from trade_krono_cli.cache import get_cache

from .screen import _classify_industry_camp


def _fetch_quotes(tickers: list[str]) -> dict[str, Any]:
    """通过腾讯批量行情取名称 / 市值 / PE / PB（失败时返回空字典）。"""
    if not tickers:
        return {}
    try:
        from trade_krono_cli.data_providers.tencent_provider import (  # noqa: PLC0415
            TencentProvider,
        )

        quotes = TencentProvider().fetch_quotes_batch(tickers)
    except Exception as exc:  # noqa: BLE001 - 行情源异常不应阻断股票池构建
        logger.warning(f"⚠️  腾讯批量行情获取失败，市值/名称将缺失: {exc}")
        return {}
    logger.info(f"📈 腾讯行情快照：{len(quotes)}/{len(tickers)} 只")
    return quotes


def _financial_workers() -> int:
    """财务抓取并发度：环境变量 UNIVERSE_FINANCIAL_WORKERS（默认 2，1-16）。

    同一 akshare 接口最大并发 2，避免单接口被高频并发打满。
    """
    try:
        n = int(os.getenv("UNIVERSE_FINANCIAL_WORKERS", "2"))
    except ValueError:
        n = 2
    return max(1, min(n, 16))


# ── 全市场批量财报（stock_yjbb_em）────────────────────────────────────────
# 进程级缓存：一次请求拿全市场最近报告期业绩（ROE/每股经营现金流/EPS/
# 每股净资产/行业），替代逐只调用 stock_financial_analysis_indicator。
# 并发安全：_yjbb_lock 保证多线程同时未命中时仅一个线程真正拉取。
_yjbb_cache: dict[str, dict[str, Any]] | None = None
_yjbb_lock = threading.Lock()


def _fetch_yjbb_batch() -> dict[str, dict[str, Any]]:
    """调用 stock_yjbb_em 获取全市场最近报告期业绩（进程内单次）。

    Returns:
        {6 位代码: {roe, operating_cashflow, eps, bps, industry}}；
        接口失败/无数据时返回空 dict（调用方回退逐只抓取）。
    """
    global _yjbb_cache
    if _yjbb_cache is not None:
        return _yjbb_cache
    with _yjbb_lock:
        if _yjbb_cache is not None:  # 双检：等锁期间可能已被其他线程补齐
            return _yjbb_cache

        result: dict[str, dict[str, Any]] = {}
        df = None
        try:
            from datetime import date

            import akshare as ak  # noqa: PLC0415

            today = date.today()
            # 报告期倒序尝试：最新报告期未披露时回退
            periods = [
                f"{today.year}0930",
                f"{today.year}0630",
                f"{today.year}0331",
                f"{today.year - 1}1231",
            ]
            for period in periods:
                try:
                    candidate = ak.stock_yjbb_em(date=period)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"stock_yjbb_em({period}) 失败: {exc}")
                    continue
                if candidate is not None and not candidate.empty:
                    df = candidate
                    logger.info(f"✅ 全市场业绩报表({period}): {len(df)} 只")
                    break
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"stock_yjbb_em 批量财报不可用: {exc}")

        if df is not None and not df.empty:
            for _, row in df.iterrows():
                code = str(row.get("股票代码", "")).strip()
                if not code:
                    continue
                result[code] = {
                    "roe": _safe_float(row.get("净资产收益率")),
                    "operating_cashflow": _safe_float(
                        row.get("每股经营现金流量")
                    ),
                    "eps": _safe_float(row.get("每股收益")),
                    "bps": _safe_float(row.get("每股净资产")),
                    "industry": str(row.get("所处行业", "")).strip() or None,
                    # 报告期戳：财报段跨日复用缓存的校验依据
                    "report_period": str(row.get("报告期", "")).strip() or None,
                }

        _yjbb_cache = result
        return result


# 估值字段（PE/PB/PCF/PS 及其近5年分位）：分母为收盘价，只能收盘后
# 拉取——盘中调用 stock_value_em 会拿到 stale 估值。财报段字段
# （ROE/扣非/现金流/负债率/分红/行业）与股价无关，盘中可拉取。
_VALUATION_FIELDS: tuple[str, ...] = (
    "pe_ttm",
    "pb",
    "pcf_ttm",
    "ps_ttm",
    "pe_percentile_5y",
    "pb_percentile_5y",
)

# 股东户数字段：stock_zh_a_gdhs 返回，与股价无关，盘中/盘后均可拉取
_HOLDER_FIELDS: tuple[str, ...] = (
    "holders_count",
    "holders_change_pct",
    "holders_avg_value",
)

# 财报段 core 缓存字段（报告期戳一致时跨日复用，省每日重拉）
_CORE_FINANCIAL_FIELDS: tuple[str, ...] = (
    "debt_to_asset",
    "roe_median_5y_10y",
    "net_profit_3y_all_positive",
    "operating_cashflow_3y_sum_positive",
    "dividend_3y_consecutive",
)

# ── 全市场股东户数批量（stock_zh_a_gdhs）────────────────────────────────────
# 进程级缓存：一次请求拿全市场最近季度股东户数，替代逐只调用。
_holder_cache: dict[str, dict[str, Any]] | None = None
_holder_lock = threading.Lock()


def _fetch_holder_batch() -> dict[str, dict[str, Any]]:
    """调用 stock_zh_a_gdhs 获取全市场股东户数（进程内单次）。

    Returns:
        {6 位裸代码: {holders_count, holders_change_pct, holders_avg_value}}；
        接口失败/无数据时返回空 dict。
    """
    global _holder_cache
    if _holder_cache is not None:
        return _holder_cache
    with _holder_lock:
        if _holder_cache is not None:  # 双检锁
            return _holder_cache

        result: dict[str, dict[str, Any]] = {}
        try:
            import akshare as ak  # noqa: PLC0415

            df = ak.stock_zh_a_gdhs()
            if df is None or df.empty:
                _holder_cache = result
                return result
            for _, row in df.iterrows():
                code = str(row.get("代码", "")).strip()
                if not code:
                    continue
                code = code.zfill(6)
                curr = _safe_float(row.get("股东户数-本次"))
                change_pct = _safe_float(row.get("股东户数-增减比例"))
                avg_value = _safe_float(row.get("户均持股市值"))
                if curr is None:
                    continue
                result[code] = {
                    "holders_count": curr,
                    "holders_change_pct": change_pct,
                    "holders_avg_value": avg_value,
                }
            logger.info(f"✅ 全市场股东户数: {len(result)} 只")
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"stock_zh_a_gdhs 批量股东户数不可用: {exc}")
        _holder_cache = result
        return result


def _fetch_holders(ticker: str, bare: str, data: dict[str, Any]) -> None:
    """从全市场股东户数批量结果中提取单只股票的户数字段，就地写入 data。"""
    batch = _fetch_holder_batch()
    holder = batch.get(bare)
    if holder:
        for k in _HOLDER_FIELDS:
            v = holder.get(k)
            if v is not None:
                data[k] = v


def _fetch_valuation(ticker: str, bare: str, data: dict[str, Any]) -> None:
    """估值段：stock_value_em（PE/PB/PCF/PS + 近5年分位），就地写入 data。

    依赖最新收盘价，仅收盘后调用（盘中调用会拿到 stale 估值）。
    """
    try:
        import akshare as ak  # noqa: PLC0415
    except ImportError:
        return
    try:
        df_val = ak.stock_value_em(symbol=bare)
        if df_val is not None and not df_val.empty:
            row = df_val.iloc[-1]
            data["pe_ttm"] = _safe_float(row.get("PE(TTM)"))
            data["pb"] = _safe_float(row.get("市净率"))
            data["pcf_ttm"] = _safe_float(row.get("市现率"))
            data["ps_ttm"] = _safe_float(row.get("市销率"))
            data["pe_percentile_5y"] = _percentile_of_history(
                df_val, "PE(TTM)"
            )
            data["pb_percentile_5y"] = _percentile_of_history(
                df_val, "市净率"
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} 估值指标获取失败: {exc}")


def _get_data_provider() -> str:
    """获取当前数据源标识（akshare/baostock/efinance 等）。"""
    try:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415
        return (get_settings().data_provider or "akshare").strip().lower()
    except Exception:  # noqa: BLE001
        return "akshare"


def _fetch_one_financial(
    ticker: str,
    date_str: str,
    cache: Any = None,
    *,
    force: bool = False,
    include_valuation: bool = True,
) -> tuple[str, dict[str, Any]]:
    """两段式抓取单只股票的财务指标（财报段 + 估值段），写回缓存。

    财报段（盘中可拉取）：yjbb 批量业绩 → 多期财务指标 → 分红历史 →
    行业。与股价无关，盘中/盘后均可执行。
    估值段（仅收盘后）：stock_value_em 的 PE/PB/PCF/PS 及近5年分位，
    分母为收盘价，盘中调用会拿到 stale 值。

    baostock 路径（_fetch_one_financial_baostock）由调用方在 DATA_PROVIDER=baostock 时使用；
    本函数始终走 akshare 路径。

    缓存策略：
    - 日缓存命中且估值字段完整 → 直接返回；
    - 日缓存命中但缺估值字段（盘中预热只写了财报段）→ 仅补估值段后写回；
    - core 缓存（财报段跨日复用）命中且报告期戳一致 → 财报段直接复用，
      跳过多期财务/分红抓取，仅补估值段；
    - 均未命中 → 两段全抓，财报段写回 core 缓存（携带报告期戳）。

    Args:
        force: True 时跳过缓存命中早退，强制重新抓取并覆盖写回
            （用于补齐旧条目缺失的多期字段；同时绕过 core 缓存）。
        include_valuation: False 时跳过估值段（盘中预热用）。

    Returns:
        (ticker, 指标 dict)；失败时 data 为空 dict。
    """
    if cache is None:
        cache = get_cache()
    bare = ticker.rsplit(".", maxsplit=1)[-1]

    # ── 缓存命中：完整直接返回；缺估值字段仅补估值段 ──────────────────
    data: dict[str, Any]
    cached = None if force else cache.get_financial(ticker, date_str)
    if cached:
        data = dict(cached)
        if include_valuation and any(
            data.get(k) is None for k in _VALUATION_FIELDS
        ):
            _fetch_valuation(ticker, bare, data)
            if any(data.get(k) is not None for k in _VALUATION_FIELDS):
                try:
                    cache.set_financial(ticker, date_str, data)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"{ticker} 财务缓存写入失败: {exc}")
        return ticker, data

    data = {}
    try:
        import akshare as ak  # noqa: PLC0415
    except ImportError:
        logger.debug("akshare 未安装，跳过财务指标获取")
        return ticker, data

    # ── 财报段（盘中可拉取）：批量财报优先 ─────────────────────────────
    yjbb = _fetch_yjbb_batch().get(bare)
    if yjbb:
        data["roe_single_period"] = yjbb["roe"]
        data["operating_cashflow_single"] = yjbb["operating_cashflow"]
        if yjbb.get("industry"):
            data["industry"] = yjbb["industry"]

    # ── 财报段跨日复用：core 缓存命中且报告期一致 → 跳过多期抓取 ──────
    core: dict[str, Any] | None = None
    if not force:
        core = cache.get_financial_core(ticker)
    core_hit = False
    if core is not None and yjbb is not None:
        current_period = yjbb.get("report_period")
        core_period = core.get("report_period")
        core_hit = bool(
            current_period
            and core_period == current_period
            and all(core.get(k) is not None for k in _CORE_FINANCIAL_FIELDS)
        )
        if core_hit:
            for k in _CORE_FINANCIAL_FIELDS:
                data[k] = core[k]  # type: ignore[index]
            if core.get("industry") and not data.get("industry"):
                data["industry"] = core["industry"]  # type: ignore[index]

    try:
        # 财务分析指标（多期）：ROE 中位数、扣非净利、经营现金流累计
        # 批量接口（stock_yjbb_em）提供单期 ROE/现金流/行业；中位数/扣非/3 年
        # 累计仍需多期数据。stable 阵营细筛依赖 net_profit_3y_all_positive /
        # operating_cashflow_3y_sum_positive（缺失即不通过），必须保留逐只调用；
        # cycle 阵营只用单期近似 + ROE 中位数否决（缺失则否决不触发，与
        # 行业数据缺失时 camp=None 不细筛的既有语义一致），可安全跳过。
        # core 缓存命中（报告期一致）时整段跳过——跨日复用省掉逐只调用。
        yjbb_camp = _classify_industry_camp(data.get("industry")) if yjbb else None
        if not core_hit and (yjbb is None or yjbb_camp == "stable"):
            try:
                df_fin = ak.stock_financial_analysis_indicator(symbol=bare)
                if df_fin is not None and not df_fin.empty:
                    latest = df_fin.iloc[-1]
                    data["debt_to_asset"] = _safe_float(
                        latest.get("资产负债率(%)")
                    )
                    data["roe_median_5y_10y"] = _median_of_column(
                        df_fin, "净资产收益率(%)"
                    )
                    data["net_profit"] = _safe_float(latest.get("净利润(元)"))
                    data["parent_net_profit"] = _safe_float(
                        latest.get("归母净利润(元)")
                    )
                    data["net_profit_3y_all_positive"] = _n_periods_all_positive(
                        df_fin, "扣除非经常性损益后的净利润(元)", n=3
                    )
                    data["operating_cashflow_3y_sum_positive"] = (
                        _n_periods_sum_positive(
                            df_fin, "每股经营性现金流(元)", n=3
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} 财务指标获取失败: {exc}")
        elif yjbb is not None:
            # 批量命中且非 stable：单期现金流为正近似 3 年累计为正
            # （最新一期为负时保守判否；单期正但历史累计负的漏判属可接受
            # 近似），ROE 中位数留 None（cycle 否决不触发）
            data["operating_cashflow_3y_sum_positive"] = (
                yjbb["operating_cashflow"] is not None
                and yjbb["operating_cashflow"] > 0
            )

        # 分红历史：是否连续 3 年分红（core 命中时随 core 缓存已复用）
        if not core_hit:
            try:
                df_div = ak.stock_history_dividend_detail(symbol=bare)
                if df_div is not None and not df_div.empty:
                    data["dividend_3y_consecutive"] = _consecutive_dividend_years(
                        df_div, n=3
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} 分红历史获取失败: {exc}")

    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} 财务指标获取异常: {exc}")

    # ── core 缓存写回：财报段抓取成功且带报告期戳时写入（跨日复用）──
    # force 模式（refresh_incomplete 补齐）同样写回，保证 core 与日缓存
    # 一致，避免次日 core 命中时又用回旧值。
    if (
        not core_hit
        and yjbb
        and yjbb.get("report_period")
        and any(data.get(k) is not None for k in _CORE_FINANCIAL_FIELDS)
    ):
        core_data: dict[str, Any] = {
            k: data[k]  # type: ignore[index]
            for k in _CORE_FINANCIAL_FIELDS
            if data.get(k) is not None
        }
        core_data["report_period"] = yjbb["report_period"]
        if data.get("industry"):
            core_data["industry"] = data["industry"]
        try:
            cache.set_financial_core(ticker, core_data)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{ticker} 财报段缓存写入失败: {exc}")

    # ── 股东户数段（与股价无关，盘中/盘后均可）────────────────────────────
    _fetch_holders(ticker, bare, data)

    # ── 估值段（仅收盘后）：PE/PB/PCF/PS + 近5年分位 ────────────────────
    if include_valuation:
        _fetch_valuation(ticker, bare, data)

    if data:
        # 行业：批量接口（stock_yjbb_em）已带行业时跳过 baostock 查询；
        # 缺失时查询并随财务数据缓存，供白名单告警等下游复用，避免重复调 baostock
        if not data.get("industry"):
            try:
                if "." in ticker:
                    bs_code = ticker
                else:
                    bare_code = ticker
                    if bare_code.startswith("6"):
                        bs_code = f"sh.{bare_code}"
                    elif bare_code.startswith(("0", "3")):
                        bs_code = f"sz.{bare_code}"
                    elif bare_code.startswith(("4", "8")):
                        bs_code = f"bj.{bare_code}"
                    else:
                        bs_code = f"sh.{bare_code}"  # 兜底
                industry = query_stock_industry(bs_code)
                if industry:
                    data["industry"] = industry
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} 行业代码获取失败: {exc}")

        # 写回持久化缓存，下轮流程直接命中，避免重复调 akshare
        try:
            cache.set_financial(ticker, date_str, data)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{ticker} 财务缓存写入失败: {exc}")

    # ── 异常值检测写回缓存前 ──────────────────────────────────────
    # 在写入持久化缓存前检测财务指标异常，供下游步骤参考
    _anomaly_reasons: list[str] = []
    if data.get("pe_ttm") is not None and data["pe_ttm"] < 0:
        _anomaly_reasons.append("pe_negative")
    if data.get("roe_median_5y_10y") is not None and data["roe_median_5y_10y"] < 0:
        _anomaly_reasons.append("roe_negative")
    if data.get("debt_to_asset") is not None and (data["debt_to_asset"] < 0 or data["debt_to_asset"] > 100):
        _anomaly_reasons.append("debt_to_asset_overflow")
    if data.get("operating_cashflow") is not None and data["operating_cashflow"] < 0:
        _anomaly_reasons.append("cashflow_negative")
    if _anomaly_reasons:
        data["_anomaly_reasons"] = _anomaly_reasons  # 标记供下游步骤参考

    # 轻量限流，避免对单只股票连续多接口调用触发限流
    time.sleep(0.2)
    return ticker, data


def _fetch_financial_metrics(
    tickers: list[str],
    date_str: str,
    *,
    workers: int | None = None,
) -> dict[str, dict[str, Any]]:
    """从 akshare 批量获取分行业筛选所需的估值与财务指标（并发）。

    每只股票最多三次 akshare 调用（详见 :func:`_fetch_one_financial`），
    先查持久化财务缓存（TTL 90 天），仅对缓存缺失的股票现场调用 akshare，
    获取结果写回缓存。

    并发由 ``UNIVERSE_FINANCIAL_WORKERS``（默认 4）控制：每个 worker 内保留
    0.2s 轻量限流，多 worker 并发推进，避免 5000+ 候选股串行抓取超出单步
    超时。全部失败时返回空字典，不阻断主流程；缺失字段在筛选时视为不通过。

    Returns:
        {ticker: {field: value}} 映射，仅包含成功获取的字段。
    """
    if not tickers:
        return {}

    n_workers = workers if workers is not None else _financial_workers()
    cache = get_cache()
    if n_workers <= 1:
        result: dict[str, dict[str, Any]] = {}
        for ticker in tickers:
            key, data = _fetch_one_financial(ticker, date_str, cache=cache)
            if data:
                result[key] = data
        return result

    from concurrent.futures import ThreadPoolExecutor

    result = {}
    with ThreadPoolExecutor(max_workers=n_workers) as executor:
        futures = [
            executor.submit(_fetch_one_financial, t, date_str, cache)
            for t in tickers
        ]
        for future in futures:
            key, data = future.result()
            if data:
                result[key] = data
    return result


def _percentile_of_history(
    df: pd.DataFrame | None, col: str, *, rows: int = 1250
) -> float | None:
    """在最近 ``rows`` 个交易日内计算最新值的历史分位（0-100）。

    分位 = 低于最新值的历史观测占比，越小表示越低估。仅用于分行业筛选。
    """
    if df is None or col not in df.columns:
        return None
    values = df[col].dropna().astype(float)
    values = values[values > 0]
    if len(values) == 0:
        return None
    window = values.tail(rows)
    current = float(window.iloc[-1])
    count_below = int((window < current).sum())
    return round((count_below / len(window)) * 100.0, 1)


def _median_of_column(df: pd.DataFrame | None, col: str) -> float | None:
    if df is None or col not in df.columns:
        return None
    values = df[col].dropna().astype(float)
    if len(values) == 0:
        return None
    return float(values.median())


def _n_periods_all_positive(
    df: pd.DataFrame | None, col: str, *, n: int = 3
) -> bool | None:
    """最近 n 期是否全部为正（数据不足 n 期返回 None）。"""
    if df is None or col not in df.columns:
        return None
    values = df[col].dropna().astype(float).tail(n)
    if len(values) < n:
        return None
    return bool((values > 0).all())


def _n_periods_sum_positive(
    df: pd.DataFrame | None, col: str, *, n: int = 3
) -> bool | None:
    """最近 n 期累计是否为正（数据不足 n 期返回 None）。"""
    if df is None or col not in df.columns:
        return None
    values = df[col].dropna().astype(float).tail(n)
    if len(values) < n:
        return None
    return bool(float(values.sum()) > 0)


def _consecutive_dividend_years(
    df: pd.DataFrame | None, *, n: int = 3
) -> bool | None:
    """最近 n 年是否每年均有分红公告（依据公告日期年份去重）。"""
    if df is None or df.empty:
        return None
    date_col = next(
        (c for c in ("公告日期", "分红公告日期", "日期") if c in df.columns), None
    )
    if date_col is None:
        return None
    dates = pd.to_datetime(df[date_col], errors="coerce").dropna()
    if len(dates) == 0:
        return None
    years = sorted({int(d.year) for d in dates})
    if len(years) < n:
        return None
    return all((years[-1] - i) in years for i in range(n))


def _safe_float(val: Any) -> float | None:
    """安全转为 float，失败返回 None。"""
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


# ═════════════════════════════════════════════════════════════════════
# baostock 财务数据获取（当 DATA_PROVIDER != akshare 时使用）
# ═════════════════════════════════════════════════════════════════════
#
# baostock 财务数据按 year+quarter 返回，不提供 PE/PB/PCF/PS 估值字段、
# 每股经营现金流、归母净利润、股东户数。这些字段在 baostock 路径下
# 保留为 None；核心财务指标（ROE、资产负债率、净利润、行业、报告期、
# 连续分红）从 baostock 获取。

from datetime import date as _date  # noqa: E402  (放在函数内部也可，此处便于模块级复用)


def _bs_code(bare: str) -> str:
    """将 6 位裸代码转为 baostock 代码（sh./sz. 前缀）。"""
    if bare.startswith("6"):
        return f"sh.{bare}"
    if bare.startswith(("0", "3")):
        return f"sz.{bare}"
    return f"sh.{bare}"  # 兜底


def _ensure_bs() -> None:
    """确保 baostock 已导入并登录。"""
    _ensure_bs_login()


def _latest_report_period() -> tuple[str, str]:
    """推断最新财报报告期的 (year, quarter)。

    根据当前月份估算：1-3月用上一年Q4，4-8月用当年Q1/Q2，9-10月用当年Q3，
    11-12月用当年Q3（Q4年报通常次年4月才披露）。
    """
    today = _date.today()
    m = today.month
    y = today.year
    if m <= 3:
        return str(y - 1), "4"
    if m <= 5:
        return str(y), "1"
    if m <= 8:
        return str(y), "2"
    if m <= 10:
        return str(y), "3"
    return str(y), "3"


def _fetch_bs_profit(bare: str, year: str, quarter: str) -> dict[str, Any] | None:
    """baostock 单期利润表数据。返回 {roeAvg, netProfit, statDate, ...} 或 None。"""
    _ensure_bs()
    try:
        assert _bs_session._bs is not None
        rs = _bs_session._bs.query_profit_data(code=_bs_code(bare), year=year, quarter=quarter)
        if rs.error_code != "0":
            return None
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        if not rows:
            return None
        row = rows[-1]
        return {f: (row[i] if i < len(row) else None) for i, f in enumerate(rs.fields)}
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{bare} baostock profit_data({year} Q{quarter}) 失败: {exc}")
        return None


def _fetch_bs_balance(bare: str, year: str, quarter: str) -> dict[str, Any] | None:
    """baostock 单期资产负债表数据。返回 {liabilityToAsset, ...} 或 None。"""
    _ensure_bs()
    try:
        assert _bs_session._bs is not None
        rs = _bs_session._bs.query_balance_data(code=_bs_code(bare), year=year, quarter=quarter)
        if rs.error_code != "0":
            return None
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        if not rows:
            return None
        row = rows[-1]
        return {f: (row[i] if i < len(row) else None) for i, f in enumerate(rs.fields)}
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{bare} baostock balance_data({year} Q{quarter}) 失败: {exc}")
        return None


def _fetch_bs_dividend_years(bare: str, years: list[str]) -> set[int]:
    """baostock 分红：返回指定年份中有分红记录的年份集合。"""
    _ensure_bs()
    found: set[int] = set()
    assert _bs_session._bs is not None
    for y in years:
        try:
            rs = _bs_session._bs.query_dividend_data(code=_bs_code(bare), year=y, yearType="report")
            if rs.error_code != "0":
                continue
            rows = []
            while rs.next():
                rows.append(rs.get_row_data())
            if rows:
                found.add(int(y))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{bare} baostock dividend_data({y}) 失败: {exc}")
    return found


def _fetch_one_financial_baostock(
    ticker: str,
    date_str: str,
    cache: Any = None,
) -> tuple[str, dict[str, Any]]:
    """baostock 路径的单只股票财务指标抓取，写回缓存。

    baostock 不提供 PE/PB/PCF/PS、估值分位、每股经营现金流、股东户数、
    归母净利润，这些字段保留为 None。核心字段从 baostock 获取：
    roe_single_period、net_profit、debt_to_asset、report_period、industry、
    roe_median_5y_10y（单期回退）、net_profit_3y_all_positive（单期正近似）。

    为避免 baostock 逐只查询过慢，每只股票仅查询：
      - 利润表最新 1 个季度（ROE、净利润、报告期）
      - 资产负债表最新 1 个季度（资产负债率）
    共约 2 次 API 调用，单只约 3~5 秒。分红字段 baostock 不查（保留 None）。

    baostock 不提供的字段（保留为 None）：
    pe_ttm, pb, pcf_ttm, ps_ttm, pe_percentile_5y, pb_percentile_5y（估值段）
    operating_cashflow_single（每股经营现金流）
    holders_count, holders_change_pct, holders_avg_value（股东户数）
    parent_net_profit（归母净利润）
    dividend_3y_consecutive（连续分红，baostock 路径暂不查询）
    """
    if cache is None:
        cache = get_cache()
    bare = ticker.rsplit(".", maxsplit=1)[-1]
    data: dict[str, Any] = {}

    # 缓存命中：直接返回
    cached = cache.get_financial(ticker, date_str)
    if cached:
        return ticker, dict(cached)

    latest_year, latest_quarter = _latest_report_period()

    # ── 利润表：ROE、净利润、报告期（最新季度）────────────────────
    profit = _fetch_bs_profit(bare, latest_year, latest_quarter)
    if profit:
        data["roe_single_period"] = _safe_float(profit.get("roeAvg"))
        data["net_profit"] = _safe_float(profit.get("netProfit"))
        rp = str(profit.get("statDate", "")).strip()
        data["report_period"] = rp or None

    # ── 资产负债表：资产负债率（最新季度）─────────────────────────
    balance = _fetch_bs_balance(bare, latest_year, latest_quarter)
    if balance:
        data["debt_to_asset"] = _safe_float(balance.get("liabilityToAsset"))

    # ── ROE 中位数：单期时回退为单期值（无法计算多期中位数）───────
    roe_v = data.get("roe_single_period")
    if roe_v is not None:
        data["roe_median_5y_10y"] = float(roe_v)

    # ── 3 年净利润是否全为正：单期正近似（baostock 多期查询过慢）───
    np_v = data.get("net_profit")
    if np_v is not None:
        data["net_profit_3y_all_positive"] = bool(np_v > 0)

    # ── 行业 ────────────────────────────────────────────────────
    try:
        industry = query_stock_industry(ticker)
        if industry:
            data["industry"] = industry
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{ticker} baostock 行业获取失败: {exc}")

    if data:
        try:
            cache.set_financial(ticker, date_str, data)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{ticker} baostock 财务缓存写入失败: {exc}")

    time.sleep(0.2)
    return ticker, data
