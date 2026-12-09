#!/usr/bin/env python3
"""scripts/universe_filter.py — 全市场统一前置股票池过滤。

在「数据获取完成」之后、「所有选股流程」之前执行，把原先只在最后汇集阶段
（``combined_stock_analysis.py`` 的 A股硬过滤）或各脚本里零散实现的硬门槛
统一前移，避免低流动性 / 停牌 / 次新 / 低价 / 小市值股票先跑完全部分析、
最后才被剔除，浪费 API 与 AI 调用。

过滤口径（单一来源，各选股线共用同一份结果）：

  - 市场：仅 A 股（剔除港股、北交所、ETF）
  - ST / *ST / 退市（名称关键词 + 元数据 is_st）
  - 次新：上市不足 30 个自然日（无 ipo_date 时按 K 线根数 < 20 判定）
  - 停牌：近 30 个交易日成交量为 0 的天数 > 5，或最新 K 线滞后超 5 个自然日
  - 低价：最新收盘价 < 1 元
  - 小市值：总市值 < 20 亿元（腾讯实时行情，缺失时不剔除，仅计数）
  - 低流动性：近 20 日日均成交额 < 5000 万元（缺失时不剔除，仅计数）

产出 ``outputs/results/universe_YYYYMMDD.json``；流程内各选股脚本通过
:func:`consume_universe` 直接消费该快照，:func:`apply_universe_filter` 保留
为单步/离线回退入口；快照缺失时回退到脚本原有逻辑（可灰度）。

用法::

    uv run python scripts/universe_filter.py                    # 最近交易日
    uv run python scripts/universe_filter.py --date 2026-11-20
    uv run python scripts/universe_filter.py --min-market-cap 20
    uv run python scripts/universe_filter.py --require-market-cap
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any  # 行情/K 线字段值类型混杂（float/int/str/None），Any 为合理

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from loguru import logger

from scripts._utils import (
    ST_NAME_KEYWORDS,
    expected_trading_day,
    get_cache_db_path,
    get_sqlite_conn,
    is_st_name,
    load_metadata_index,
    market_key,
)
from scripts._utils.kline_share import get_kline_cached
from trade_krono_cli.bs_session import query_stock_industry
from trade_krono_cli.cache import get_cache
from trade_krono_cli.kline_quality import repair_kline_df

# ── 文件命名 ────────────────────────────────────────────────────────────────
UNIVERSE_FILE_PREFIX = "universe_"

# L3 一次产出、下游直接消费的股票池快照路径可通过环境变量覆盖；
# 未设置时退化为结果目录约定 outputs/results/universe_YYYYMMDD.json。
UNIVERSE_FILE_ENV = "TRADING_KRONO_UNIVERSE_FILE"

# ── 硬门槛默认值 ────────────────────────────────────────────────────────────
# 市值下限按用户要求统一为 20 亿元（原 _utils.MIN_MARKET_CAP_YI=50 仅供
# macd_ma/double_ma 等旧脚本使用，统一前置池按 20 亿执行）。
MIN_LISTING_DAYS = 30
MIN_LISTING_BARS = 20
MAX_SUSPENSION_DAYS_30D = 5
MIN_PRICE = 1.0
MIN_AVG_AMOUNT_20D = 50_000_000.0
MAX_STALE_CALENDAR_DAYS = 5
DEFAULT_MIN_MARKET_CAP_YI = 20.0
# 行情文件最多回看天数（周末/节假日/手动重放时容忍旧文件）
UNIVERSE_MAX_AGE_DAYS = 7

# ── 剔除原因键（供统计与审计）──────────────────────────────────────────────
REASON_LABELS: dict[str, str] = {
    "hk": "港股",
    "bse": "北交所",
    "etf": "ETF",
    "st": "ST/退市",
    "new_listing": "次新",
    "suspended": "停牌",
    "stale": "行情滞后",
    "low_price": "低价",
    "low_market_cap": "市值不足",
    "low_liquidity": "流动性不足",
    "no_data": "无 K 线数据",
    "invalid_code": "代码非法",
    # 分行业财务筛选剔除原因
    "pe_stable_fail": "稳定盈利PE/分位不达标",
    "profit_stable_fail": "扣非净利/现金流不达标",
    "cycle_screen_fail": "周期行业财务筛选不通过",
    "roe_too_low": "长期ROE过低（价值陷阱）",
}

# ── 行业分类映射（akshare 行业名称关键词 → 阵营）────────────────────────────
# 稳定盈利行业：消费 / 医药 / 公用 / 软件
STABLE_INDUSTRY_KEYWORDS: tuple[str, ...] = (
    "食品饮料", "家用轻工", "纺织服装", "商业贸易", "餐饮旅游",
    "医药商业", "中药", "化学制药", "生物制品", "医疗服务", "医疗器械",
    "电力", "燃气", "水务", "公用事业",
    "软件开发", "计算机设备", "通信设备", "互联网服务", "电子元件",
)
# 重资产周期行业：钢铁 / 煤炭 / 有色 / 航运 / 化工 / 地产 / 水泥
CYCLE_INDUSTRY_KEYWORDS: tuple[str, ...] = (
    "钢铁", "煤炭", "有色金属", "航运", "海运", "港口",
    "化工", "化学制品", "化纤", "塑料", "橡胶",
    "地产", "房地产", "建筑装饰", "建筑材料", "水泥",
)


@dataclass(frozen=True)
class UniverseRules:
    """前置过滤阈值（CLI 可覆盖，写入快照便于审计）。"""

    min_market_cap_yi: float = DEFAULT_MIN_MARKET_CAP_YI
    min_listing_days: int = MIN_LISTING_DAYS
    min_listing_bars: int = MIN_LISTING_BARS
    max_suspension_days_30d: int = MAX_SUSPENSION_DAYS_30D
    min_price: float = MIN_PRICE
    min_avg_amount_20d: float = MIN_AVG_AMOUNT_20D
    max_stale_calendar_days: int = MAX_STALE_CALENDAR_DAYS
    require_market_cap: bool = False

    # ── 分行业财务筛选（默认开启，对前置股票池做二次细筛）─────────────
    enable_industry_screen: bool = True
    """是否启用分行业财务筛选（稳定盈利 / 重资产周期两套）。"""
    # 第一套：稳定盈利行业阈值
    pe_max_stable: float = 30.0
    """稳定盈利行业 PE(TTM) 上限。"""
    pe_percentile_max_stable: float = 30.0
    """稳定盈利行业 PE 近5年分位上限（0-100）。"""
    cfo_net_profit_min_stable: float = 0.8
    """稳定盈利行业 经营现金流/净利润 下限。"""
    # 第二套：重资产周期行业阈值
    pb_max_cycle: float = 1.0
    """周期行业 PB 上限。"""
    pb_percentile_max_cycle: float = 20.0
    """周期行业 PB 近5年分位上限（0-100）。"""
    pcf_max_cycle: float = 8.0
    """周期行业 PCF(TTM) 上限。"""
    ev_ebitda_max_cycle: float = 5.0
    """周期行业 EV/EBITDA 上限。"""
    dividend_yield_min_cycle: float = 3.0
    """周期行业 股息率(TTM) 下限（%）。"""
    debt_to_asset_max_cycle: float = 70.0
    """周期行业 资产负债率 上限（%）。"""
    roe_median_min_cycle: float = 5.0
    """周期行业 近5-10年ROE中位数 下限（%）。"""
    roe_median_exclude_cycle: float = 3.0
    """周期行业 长期ROE中位数低于此值直接剔除（%）。"""

    def to_dict(self) -> dict[str, float | int | bool]:
        """转为可 JSON 序列化的字典。"""
        return asdict(self)


@dataclass
class TickerMetrics:
    """单只股票的过滤指标（市值/名称来自实时行情，其余来自本地 K 线）。"""

    ticker: str
    name: str = ""
    bars: int = 0
    last_date: str = ""
    close: float | None = None
    avg_amount_20d: float | None = None
    suspension_days_30d: int = 0
    market_cap_yi: float | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    turnover: float | None = None
    listing_days: int | None = None
    # ── 行业 / 财务字段（分行业筛选所需）──────────────────────────
    industry: str | None = None  # 所属行业（akshare 行业名称）
    ps_ttm: float | None = None  # 市销率 TTM
    pcf_ttm: float | None = None  # 市现率 TTM
    ev_ebitda: float | None = None  # EV/EBITDA
    dividend_yield: float | None = None  # 股息率 TTM（%）
    debt_to_asset: float | None = None  # 资产负债率（%）
    roe_median_5y_10y: float | None = None  # 近5-10年 ROE 中位数（%）
    pe_percentile_5y: float | None = None  # PE 近5年历史分位（0-100）
    pb_percentile_5y: float | None = None  # PB 近5年历史分位（0-100）
    net_profit_3y_all_positive: bool | None = None  # 扣非净利连续3年是否全为正
    operating_cashflow_3y_sum_positive: bool | None = None  # 近3年经营现金流累计是否>0
    dividend_3y_consecutive: bool | None = None  # 是否连续3年分红
    industry_camp: str | None = None  # "stable" | "cycle" | "other"
    reasons: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """无任何剔除原因即通过。"""
        return not self.reasons

    def to_dict(self) -> dict[str, Any]:
        """转为可 JSON 序列化的字典。"""
        return {
            "name": self.name,
            "bars": self.bars,
            "last_date": self.last_date,
            "close": self.close,
            "avg_amount_20d": self.avg_amount_20d,
            "suspension_days_30d": self.suspension_days_30d,
            "market_cap_yi": self.market_cap_yi,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "turnover": self.turnover,
            "listing_days": self.listing_days,
            # 财务 / 行业字段
            "industry": self.industry,
            "ps_ttm": self.ps_ttm,
            "pcf_ttm": self.pcf_ttm,
            "ev_ebitda": self.ev_ebitda,
            "dividend_yield": self.dividend_yield,
            "debt_to_asset": self.debt_to_asset,
            "roe_median_5y_10y": self.roe_median_5y_10y,
            "pe_percentile_5y": self.pe_percentile_5y,
            "pb_percentile_5y": self.pb_percentile_5y,
            "net_profit_3y_all_positive": self.net_profit_3y_all_positive,
            "operating_cashflow_3y_sum_positive": self.operating_cashflow_3y_sum_positive,
            "dividend_3y_consecutive": self.dividend_3y_consecutive,
            "industry_camp": self.industry_camp,
            "reasons": self.reasons,
        }


# ─────────────────────────────────────────────────────────────────────────────
# K 线指标
# ─────────────────────────────────────────────────────────────────────────────


def _normalize_kline(df: pd.DataFrame) -> pd.DataFrame | None:
    """统一 K 线时间列并升序排序，缺列时返回 None。"""
    if df is None or df.empty:
        return None
    ts_col = "timestamps" if "timestamps" in df.columns else None
    if ts_col is None and "timestamp" in df.columns:
        ts_col = "timestamp"
    if ts_col is None or "close" not in df.columns:
        return None
    df = df.copy()
    df[ts_col] = pd.to_datetime(df[ts_col])
    df = df.sort_values(ts_col).reset_index(drop=True)
    if ts_col != "timestamps":
        df = df.rename(columns={ts_col: "timestamps"})
    # 使用前清洗：脏 K 线会直接扭曲停牌天数/低价/波动率等硬门槛判定。
    repaired = repair_kline_df(df)
    if repaired is None or repaired.empty:
        return None
    return repaired


def compute_kline_metrics(
    df: pd.DataFrame | None,
    date_str: str,
    *,
    min_rows: int = 1,
) -> dict[str, Any]:
    """从单只股票日线计算过滤所需指标。

    Args:
        df: 日线 DataFrame（需含 ``timestamps``/``timestamp`` 与 ``close``）。
        date_str: 分析日期（YYYY-MM-DD），晚于该日期的行会被忽略。
        min_rows: 少于该行数时视为无有效数据。

    Returns:
        ``{"bars", "last_date", "close", "avg_amount_20d", "suspension_days_30d"}``。
    """
    out: dict[str, Any] = {
        "bars": 0,
        "last_date": "",
        "close": None,
        "avg_amount_20d": None,
        "suspension_days_30d": 0,
    }
    kline = _normalize_kline(df)
    if kline is None:
        return out
    kline = kline.loc[kline["timestamps"] <= pd.Timestamp(date_str)]
    if len(kline) < min_rows:
        return out

    close = kline["close"].astype(float)
    out["bars"] = int(len(kline))
    out["last_date"] = kline["timestamps"].iloc[-1].strftime("%Y-%m-%d")
    out["close"] = float(close.iloc[-1])

    amount_col = "amount" if "amount" in kline.columns else None
    if amount_col is not None:
        amounts = kline[amount_col].astype(float)
    elif "volume" in kline.columns:
        # 无成交额列时用 收盘价 × 成交量 估算（与 a_stock_screen 口径一致）
        amounts = close * kline["volume"].astype(float)
    else:
        amounts = None
    if amounts is not None and len(amounts) > 0:
        out["avg_amount_20d"] = float(amounts.tail(20).mean())

    if "volume" in kline.columns:
        volumes = kline["volume"].astype(float).tail(30)
        out["suspension_days_30d"] = int((volumes <= 0).sum())

    return out


def _read_kline_metrics(
    ticker: str,
    db_path: str | Path,
    date_str: str,
) -> dict[str, Any]:
    """从 kline_cache 读取单只股票日线并计算指标（读取失败返回空指标）。

    复用 scripts._utils.kline_share.get_kline_cached 的进程内缓存，
    避免逐只重复的 SQLite 查询与 pickle 反序列化。
    """
    df = get_kline_cached(ticker, str(db_path), date_str)
    return compute_kline_metrics(df, date_str)


# ─────────────────────────────────────────────────────────────────────────────
# 门槛判定
# ─────────────────────────────────────────────────────────────────────────────


def _stale_days(date_str: str, last_date: str) -> int:
    """最新 K 线距分析日期的自然日数（无数据返回极大值）。"""
    if not last_date:
        return 10**6
    try:
        delta = datetime.strptime(date_str, "%Y-%m-%d") - datetime.strptime(
            last_date, "%Y-%m-%d"
        )
    except ValueError:
        return 10**6
    return max(0, delta.days)


def _classify_industry_camp(industry: str | None) -> str | None:
    """根据行业名称关键词将股票归入稳定盈利 / 重资产周期 / 其他阵营。

    返回 "stable"、"cycle" 或 None（无法归类，视为 other，不做财务细筛）。
    """
    if not industry:
        return None
    ind = industry.lower()
    for kw in STABLE_INDUSTRY_KEYWORDS:
        if kw.lower() in ind:
            return "stable"
    for kw in CYCLE_INDUSTRY_KEYWORDS:
        if kw.lower() in ind:
            return "cycle"
    return None


def _eval_stable_screen(
    metrics: TickerMetrics,
    rules: UniverseRules,
) -> list[str]:
    """第一套：稳定盈利行业（消费、医药、公用、软件）。

    全部三条必须同时满足：
      - PE(TTM) < pe_max_stable 且 PE 近5年分位 < pe_percentile_max_stable
      - 扣非净利润连续 3 年为正
      - 经营现金流 / 净利润 > cfo_net_profit_min_stable
    """
    reasons: list[str] = []

    # 条件 1：PE 绝对值 + 历史分位
    pe_ok = False
    if metrics.pe_ttm is not None and metrics.pe_percentile_5y is not None:
        pe_ok = (
            metrics.pe_ttm < rules.pe_max_stable
            and metrics.pe_percentile_5y < rules.pe_percentile_max_stable
        )
    if not pe_ok:
        reasons.append("pe_stable_fail")

    # 条件 2：扣非净利连续 3 年为正
    if metrics.net_profit_3y_all_positive is not True:
        reasons.append("profit_stable_fail")

    # 条件 3：经营现金流 / 净利润 > 下限
    if (
        metrics.operating_cashflow_3y_sum_positive is not True
    ):
        # 无 CFO/净利数据或累计非正 → 不通过
        reasons.append("profit_stable_fail")

    return reasons


def _eval_cycle_screen(
    metrics: TickerMetrics,
    rules: UniverseRules,
) -> list[str]:
    """第二套：重资产周期行业（钢铁/煤炭/有色/航运/化工/地产/水泥）。

    否决项：近5-10年 ROE 中位数 < roe_median_exclude_cycle → 直接剔除（价值陷阱）。
    候选池判定：同时满足以下三条即进候选池：
      - PB < 1 且 PB 近5年分位 < 20%（资产底座安全边际）
      - 近 3 年经营现金流累计 > 0（排雷纸面利润）
      - 股息率(TTM) > 3% 且 连续 3 年分红（底部安全垫）

    PCF < 8 或 EV/EBITDA < 5、PS < 行业中位数、资产负债率 < 70%、ROE 中位数 > 5%
    作为参考指标，不作为硬门槛（PE 已从主筛降级为参考）。
    """
    reasons: list[str] = []

    # 否决项：长期 ROE 中位数太低 → 直接踢掉
    if (
        metrics.roe_median_5y_10y is not None
        and metrics.roe_median_5y_10y < rules.roe_median_exclude_cycle
    ):
        reasons.append("roe_too_low")
        return reasons

    # 候选池三条核心判定
    pb_ok = False
    if metrics.pb is not None and metrics.pb_percentile_5y is not None:
        pb_ok = (
            metrics.pb < rules.pb_max_cycle
            and metrics.pb_percentile_5y < rules.pb_percentile_max_cycle
        )
    cfo_ok = metrics.operating_cashflow_3y_sum_positive is True
    div_ok = metrics.dividend_3y_consecutive is True

    if not (pb_ok and cfo_ok and div_ok):
        reasons.append("cycle_screen_fail")

    return reasons


def evaluate_ticker(
    metrics: TickerMetrics,
    date_str: str,
    rules: UniverseRules,
    *,
    is_st: bool = False,
) -> list[str]:
    """按硬门槛逐条判定，返回剔除原因列表（空列表表示通过）。

    Args:
        metrics: 单只股票的指标（已含实时行情字段）。
        date_str: 分析日期（YYYY-MM-DD）。
        rules: 过滤阈值。
        is_st: 元数据标记的 ST（与名称关键词取并集）。

    Returns:
        剔除原因键列表，如 ``["new_listing", "low_liquidity"]``。
    """
    reasons: list[str] = []

    if metrics.bars <= 0 or metrics.close is None:
        reasons.append("no_data")
        return reasons

    if is_st or is_st_name(metrics.name, ST_NAME_KEYWORDS):
        reasons.append("st")

    if metrics.listing_days is not None:
        if metrics.listing_days < rules.min_listing_days:
            reasons.append("new_listing")
    elif metrics.bars < rules.min_listing_bars:
        reasons.append("new_listing")

    if metrics.suspension_days_30d > rules.max_suspension_days_30d:
        reasons.append("suspended")
    elif _stale_days(date_str, metrics.last_date) > rules.max_stale_calendar_days:
        reasons.append("stale")

    if metrics.close < rules.min_price:
        reasons.append("low_price")

    if metrics.market_cap_yi is not None:
        if metrics.market_cap_yi < rules.min_market_cap_yi:
            reasons.append("low_market_cap")
    elif rules.require_market_cap:
        reasons.append("low_market_cap")

    if (
        metrics.avg_amount_20d is not None
        and metrics.avg_amount_20d < rules.min_avg_amount_20d
    ):
        reasons.append("low_liquidity")

    # ── 分行业财务筛选（仅在启用且硬门槛已通过时执行）─────────────
    if not reasons and rules.enable_industry_screen:
        camp = _classify_industry_camp(metrics.industry)
        metrics.industry_camp = camp
        # 未知行业（camp is None）不做行业财务细筛，避免误剔除
        if camp == "stable":
            reasons.extend(_eval_stable_screen(metrics, rules))
        elif camp == "cycle":
            reasons.extend(_eval_cycle_screen(metrics, rules))

    return reasons


def _listing_days_from_meta(meta: dict[str, object], date_str: str) -> int | None:
    """从元数据 ipo_date 推算上市自然日数（无 ipo_date 返回 None）。"""
    ipo = meta.get("ipo_date")
    if not isinstance(ipo, str) or not ipo.strip():
        return None
    try:
        return (datetime.strptime(date_str, "%Y-%m-%d") - datetime.strptime(ipo[:10], "%Y-%m-%d")).days
    except ValueError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# 快照构建
# ─────────────────────────────────────────────────────────────────────────────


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
    """财务抓取并发度：环境变量 UNIVERSE_FINANCIAL_WORKERS（默认 4，1-16）。"""
    try:
        n = int(os.getenv("UNIVERSE_FINANCIAL_WORKERS", "4"))
    except ValueError:
        n = 4
    return max(1, min(n, 16))


def _fetch_one_financial(
    ticker: str,
    date_str: str,
    cache: Any = None,
) -> tuple[str, dict[str, Any]]:
    """抓取单只股票的财务指标（缓存优先，失败返回空字典）。

    每只股票最多三次 akshare 调用：
      - 估值历史（stock_value_em）：PE(TTM)/PB/PCF/PS 及其近5年历史分位
      - 财务分析（stock_financial_analysis_indicator）：ROE/资产负债率/扣非净利/经营现金流
      - 分红历史（stock_history_dividend_detail）：连续分红判断

    先查持久化财务缓存（TTL 90 天），命中则跳过 akshare 现场调用；
    获取结果写回缓存。worker 内保留 0.2s 轻量限流。
    """
    if cache is None:
        cache = get_cache()
    # 先查持久化缓存，命中则跳过 akshare 现场调用
    cached = cache.get_financial(ticker, date_str)
    if cached:
        return ticker, cached

    try:
        import akshare as ak  # noqa: PLC0415
    except ImportError:
        logger.debug("akshare 未安装，跳过财务指标获取")
        return ticker, {}

    bare = ticker.rsplit(".", maxsplit=1)[-1]
    data: dict[str, Any] = {}
    try:
        # 估值历史：PE(TTM)/PB/PCF/PS，用于最新估值与近5年历史分位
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

        # 财务分析指标（多期）：ROE、资产负债率、扣非净利、经营现金流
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

        # 分红历史：是否连续 3 年分红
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

    if data:
        # 行业代码：随财务数据一并缓存，供白名单告警等下游复用，避免重复调 baostock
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
    df: pd.DataFrame, col: str, *, rows: int = 1250
) -> float | None:
    """在最近 ``rows`` 个交易日内计算最新值的历史分位（0-100）。

    分位 = 低于最新值的历史观测占比，越小表示越低估。仅用于分行业筛选。
    """
    if col not in df.columns:
        return None
    values = df[col].dropna().astype(float)
    values = values[values > 0]
    if len(values) == 0:
        return None
    window = values.tail(rows)
    current = float(window.iloc[-1])
    count_below = int((window < current).sum())
    return round((count_below / len(window)) * 100.0, 1)


def _median_of_column(df: pd.DataFrame, col: str) -> float | None:
    if col not in df.columns:
        return None
    values = df[col].dropna().astype(float)
    if len(values) == 0:
        return None
    return float(values.median())


def _n_periods_all_positive(
    df: pd.DataFrame, col: str, *, n: int = 3
) -> bool | None:
    """最近 n 期是否全部为正（数据不足 n 期返回 None）。"""
    if col not in df.columns:
        return None
    values = df[col].dropna().astype(float).tail(n)
    if len(values) < n:
        return None
    return bool((values > 0).all())


def _n_periods_sum_positive(
    df: pd.DataFrame, col: str, *, n: int = 3
) -> bool | None:
    """最近 n 期累计是否为正（数据不足 n 期返回 None）。"""
    if col not in df.columns:
        return None
    values = df[col].dropna().astype(float).tail(n)
    if len(values) < n:
        return None
    return bool(float(values.sum()) > 0)


def _consecutive_dividend_years(
    df: pd.DataFrame, *, n: int = 3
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


def build_universe(
    date_str: str | None = None,
    *,
    rules: UniverseRules | None = None,
    quotes: dict[str, Any] | None = None,
    metadata: dict[str, dict[str, object]] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """构建统一前置股票池快照。

    Args:
        date_str: 分析日期（YYYY-MM-DD），缺省为最近交易日。
        rules: 过滤阈值，缺省使用模块默认值（市值 20 亿等）。
        quotes: 可注入的实时行情（``ticker -> RealtimeQuote``），便于测试；
            ``None`` 时通过腾讯批量行情拉取。
        metadata: 元数据索引，缺省 :func:`load_metadata_index`。
        db_path: 缓存数据库路径，缺省 :func:`get_cache_db_path`。

    Returns:
        可直接写盘的快照字典（date / rules / universe / rejected / stats）。
    """
    rules = rules or UniverseRules()
    date_str = date_str or expected_trading_day()
    metadata = metadata if metadata is not None else load_metadata_index()
    db_path = db_path or get_cache_db_path()

    conn = get_sqlite_conn(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT ticker FROM kline_cache").fetchall()
        all_tickers = sorted(str(r[0]) for r in rows)

        rejected: dict[str, list[str]] = {}
        a_tickers: list[str] = []
        for ticker in all_tickers:
            key = market_key(ticker)
            if key in ("hk", "bse", "etf"):
                rejected.setdefault(key, []).append(ticker)
            elif key == "a":
                a_tickers.append(ticker)
            else:
                rejected.setdefault("invalid_code", []).append(ticker)

        logger.info(
            f"📊 前置股票池：缓存 {len(all_tickers)} 只，A股候选 {len(a_tickers)} 只，"
            f"按市场剔除 港股 {len(rejected.get('hk', []))} / 北交所 {len(rejected.get('bse', []))}"
            f" / ETF {len(rejected.get('etf', []))}"
            f" / 无效代码 {len(rejected.get('invalid_code', []))}"
        )

        if quotes is None:
            quotes = _fetch_quotes(a_tickers)

        # 启用分行业筛选时，第一轮仅跑硬门槛；财务数据获取后再跑行业细筛
        rules_hard = replace(rules, enable_industry_screen=False)

        metrics_map: dict[str, TickerMetrics] = {}
        st_flags: dict[str, bool] = {}
        for ticker in a_tickers:
            km = _read_kline_metrics(ticker, db_path, date_str)
            meta = metadata.get(ticker) or metadata.get(ticker.split(".")[-1]) or {}
            if not isinstance(meta, dict):
                meta = {}
            quote = quotes.get(ticker)
            name = str(getattr(quote, "name", "") or meta.get("name") or "").strip()
            # 行业：优先来自元数据，缺失时尝试从行情/元数据补全
            industry = (
                str(meta.get("industry") or "").strip() or None
            )
            is_st = bool(meta.get("is_st"))
            st_flags[ticker] = is_st
            m = TickerMetrics(
                ticker=ticker,
                name=name,
                industry=industry,
                bars=int(km["bars"]),
                last_date=str(km["last_date"]),
                close=km["close"],
                avg_amount_20d=km["avg_amount_20d"],
                suspension_days_30d=int(km["suspension_days_30d"]),
                market_cap_yi=(
                    float(quote.market_cap)
                    if quote is not None and getattr(quote, "market_cap", None) is not None
                    else None
                ),
                pe_ttm=(
                    float(quote.pe)
                    if quote is not None and getattr(quote, "pe", None) is not None
                    else None
                ),
                pb=(
                    float(quote.pb)
                    if quote is not None and getattr(quote, "pb", None) is not None
                    else None
                ),
                turnover=(
                    float(quote.turnover)
                    if quote is not None and getattr(quote, "turnover", None) is not None
                    else None
                ),
                listing_days=_listing_days_from_meta(meta, date_str),
            )
            m.reasons = evaluate_ticker(
                m, date_str, rules_hard, is_st=is_st
            )
            metrics_map[ticker] = m

        # ── 分行业财务筛选：仅对硬门槛通过的候选获取财务指标 ───────────
        if rules.enable_industry_screen:
            candidates = [t for t, m in metrics_map.items() if not m.reasons]
            if candidates:
                financial_data = _fetch_financial_metrics(candidates, date_str)
                for ticker, data in financial_data.items():
                    m = metrics_map[ticker]
                    m.pe_ttm = data.get("pe_ttm", m.pe_ttm)
                    m.pb = data.get("pb", m.pb)
                    m.pcf_ttm = data.get("pcf_ttm", m.pcf_ttm)
                    m.ps_ttm = data.get("ps_ttm", m.ps_ttm)
                    m.pe_percentile_5y = data.get("pe_percentile_5y")
                    m.pb_percentile_5y = data.get("pb_percentile_5y")
                    m.debt_to_asset = data.get("debt_to_asset")
                    m.roe_median_5y_10y = data.get("roe_median_5y_10y")
                    m.net_profit_3y_all_positive = data.get(
                        "net_profit_3y_all_positive"
                    )
                    m.operating_cashflow_3y_sum_positive = data.get(
                        "operating_cashflow_3y_sum_positive"
                    )
                    m.dividend_3y_consecutive = data.get("dividend_3y_consecutive")
                    m.industry_camp = _classify_industry_camp(m.industry)
                    m.reasons = evaluate_ticker(
                        m, date_str, rules, is_st=st_flags[ticker]
                    )
    finally:
        conn.close()

    universe: list[str] = []
    for ticker, m in metrics_map.items():
        if m.passed:
            universe.append(ticker)
        else:
            for reason in m.reasons:
                rejected.setdefault(reason, []).append(ticker)

    missing_market_cap = sum(
        1 for m in metrics_map.values() if m.market_cap_yi is None
    )
    missing_liquidity = sum(1 for m in metrics_map.values() if m.avg_amount_20d is None)

    rejected_stats: dict[str, int] = {
        k: len(v) for k, v in sorted(rejected.items(), key=lambda x: -len(x[1]))
    }

    stats: dict[str, object] = {
        "cached_tickers": len(all_tickers),
        "a_candidates": len(a_tickers),
        "passed": len(universe),
        "rejected_total": len(a_tickers) - len(universe),
        "rejected": rejected_stats,
        "missing_market_cap": missing_market_cap,
        "missing_liquidity": missing_liquidity,
    }

    logger.info(
        f"✅ 前置股票池：通过 {len(universe)}/{len(a_tickers)} 只"
        f"（剔除 {len(a_tickers) - len(universe)} 只）"
    )
    for reason, count in rejected_stats.items():
        if count:
            logger.info(f"    · {REASON_LABELS.get(reason, reason)}: {count} 只")
    if missing_market_cap:
        logger.warning(
            f"⚠️  {missing_market_cap} 只缺少总市值（行情缺失，未剔除；"
            f"如需强制剔除请加 --require-market-cap）"
        )

    return {
        "date": date_str,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rules": rules.to_dict(),
        "universe": universe,
        "rejected": rejected,
        "stats": stats,
        "metrics": {t: m.to_dict() for t, m in metrics_map.items()},
    }


# ─────────────────────────────────────────────────────────────────────────────
# 快照读写 / 供各选股脚本调用
# ─────────────────────────────────────────────────────────────────────────────


def universe_path(date_str: str) -> Path:
    """返回指定日期的股票池快照路径。"""
    from trade_krono_cli.config import get_settings  # noqa: PLC0415

    results_dir = Path(get_settings().results_dir)
    return results_dir / f"{UNIVERSE_FILE_PREFIX}{date_str.replace('-', '')}.json"


def save_universe(snapshot: dict[str, Any], path: Path | None = None) -> Path:
    """把快照写入 ``outputs/results/universe_YYYYMMDD.json``（原子写）。"""
    target = path or universe_path(str(snapshot["date"]))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    logger.info(f"💾 股票池快照已写入: {target}")
    return target


def load_universe(
    date_str: str | None = None,
    *,
    max_age_days: int = UNIVERSE_MAX_AGE_DAYS,
) -> dict[str, Any] | None:
    """读取股票池快照（指定日期缺失时回退到最近 ``max_age_days`` 天内的文件）。

    Args:
        date_str: 目标日期（YYYY-MM-DD），缺省为最近交易日。
        max_age_days: 允许回退的最大天数（周末/节假日/手动重放）。

    Returns:
        快照字典；找不到时返回 None。
    """
    date_str = date_str or expected_trading_day()
    exact = universe_path(date_str)
    if exact.exists():
        return _read_snapshot(exact)

    from trade_krono_cli.config import get_settings  # noqa: PLC0415

    results_dir = Path(get_settings().results_dir)
    candidates = sorted(results_dir.glob(f"{UNIVERSE_FILE_PREFIX}*.json"), reverse=True)
    try:
        target_ts = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        target_ts = datetime.now()
    for path in candidates:
        stamp = path.stem.removeprefix(UNIVERSE_FILE_PREFIX)
        try:
            age = abs((target_ts - datetime.strptime(stamp, "%Y%m%d")).days)
        except ValueError:
            continue
        if age <= max_age_days:
            snapshot = _read_snapshot(path)
            if snapshot is not None:
                logger.debug(f"使用 {path.name} 作为 {date_str} 的前置股票池")
                return snapshot
    return None


def _read_snapshot(path: Path) -> dict[str, Any] | None:
    """读取并校验快照文件（损坏时返回 None）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(f"⚠️  股票池快照读取失败（{path}）: {exc}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("universe"), list):
        logger.warning(f"⚠️  股票池快照格式异常: {path}")
        return None
    return data


def _universe_from_snapshot(
    tickers: list[str],
    snapshot: dict[str, Any],
    *,
    label: str = "",
    keep_hk: bool = True,
) -> list[str]:
    """基于已加载的快照对 tickers 做 6 位裸代码交集过滤（不再二次读盘）。"""
    allowed = {t.split(".")[-1] for t in snapshot.get("universe", [])}
    reasons_by_ticker: dict[str, str] = {}
    for reason, codes in (snapshot.get("rejected") or {}).items():
        for code in codes:
            reasons_by_ticker.setdefault(str(code), reason)

    kept: list[str] = []
    dropped: dict[str, int] = {}
    for ticker in tickers:
        key = market_key(ticker)
        if key == "hk" and keep_hk:
            kept.append(ticker)
            continue
        bare = ticker.split(".")[-1]
        if bare in allowed:
            kept.append(ticker)
            continue
        reason = reasons_by_ticker.get(ticker) or reasons_by_ticker.get(bare) or key
        dropped[reason] = dropped.get(reason, 0) + 1

    if dropped:
        detail = "、".join(
            f"{REASON_LABELS.get(r, r)} {n} 只"
            for r, n in sorted(dropped.items(), key=lambda x: -x[1])
        )
        logger.info(
            f"🧹 [{label}] 股票池快照过滤：{len(tickers)} → {len(kept)} 只（剔除 {detail}）"
        )
    else:
        logger.info(f"🧹 [{label}] 股票池快照过滤：{len(tickers)} 只全部通过")
    return kept


def apply_universe_filter(
    tickers: list[str],
    date_str: str | None = None,
    *,
    label: str = "",
    keep_hk: bool = True,
    strict: bool = False,
) -> list[str]:
    """把股票列表与当日前置股票池求交集（单步/离线回退入口）。

    快照缺失时默认原样返回（灰度回退），``strict=True`` 时抛 ``FileNotFoundError``。
    流程内默认走 :func:`consume_universe`（L3 一次产出，下游直接消费快照）。

    Args:
        tickers: 待过滤的 ticker 列表（带前缀或 6 位裸代码均可）。
        date_str: 分析日期，缺省为最近交易日。
        label: 日志标签（脚本名）。
        keep_hk: 是否保留港股（港股无 A 股 ST/停牌口径，白名单分析仍需）。
        strict: 快照缺失时是否报错。

    Returns:
        过滤后的 ticker 列表（保持原顺序）。
    """
    snapshot = load_universe(date_str)
    if snapshot is None:
        message = (
            f"未找到前置股票池快照（{date_str or expected_trading_day()}），"
            f"跳过统一过滤，沿用脚本原有股票池"
        )
        if strict:
            raise FileNotFoundError(message)
        logger.warning(f"⚠️  [{label}] {message}")
        return list(tickers)
    return _universe_from_snapshot(tickers, snapshot, label=label, keep_hk=keep_hk)


def resolve_universe_file(date_str: str | None = None) -> Path:
    """返回本轮应消费的股票池快照路径。

    优先级：环境变量 ``TRADING_KRONO_UNIVERSE_FILE`` > 结果目录约定
    ``outputs/results/universe_YYYYMMDD.json``。
    """
    env_file = os.getenv(UNIVERSE_FILE_ENV)
    if env_file:
        return Path(env_file)
    return universe_path(date_str or expected_trading_day())


def load_universe_tickers(date_str: str | None = None) -> list[str] | None:
    """从快照文件读取当日股票池（带前缀 ticker 列表）；缺失或损坏返回 None。"""
    snapshot = _read_snapshot(resolve_universe_file(date_str))
    if snapshot is None:
        return None
    return [str(t) for t in snapshot.get("universe", [])]


def consume_universe(
    tickers: list[str],
    date_str: str | None = None,
    *,
    label: str = "",
    keep_hk: bool = True,
) -> list[str]:
    """以 L3 已产出的股票池快照为单一真源对 tickers 做交集过滤。

    ``universe`` step 在 L3 完成一次快照产出，下游选股脚本直接读取该快照，
    不再各自调用 :func:`apply_universe_filter`。快照缺失（单步/离线运行）
    时回退到 :func:`apply_universe_filter`，其内部再缺失时原样返回并发出
    警告，保持灰度兼容。

    Args:
        tickers: 待过滤的 ticker 列表（带前缀或 6 位裸代码均可）。
        date_str: 分析日期，缺省为最近交易日。
        label: 日志标签（脚本名）。
        keep_hk: 是否保留港股（港股无 A 股 ST/停牌口径，白名单分析仍需）。

    Returns:
        过滤后的 ticker 列表（保持原顺序）。
    """
    date_str = date_str or expected_trading_day()
    snapshot = _read_snapshot(resolve_universe_file(date_str))
    if snapshot is None:
        return apply_universe_filter(tickers, date_str, label=label, keep_hk=keep_hk)
    return _universe_from_snapshot(tickers, snapshot, label=label, keep_hk=keep_hk)


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="全市场统一前置股票池过滤（A股）")
    parser.add_argument(
        "--date", default=None, help="分析日期 YYYY-MM-DD（默认最近交易日）"
    )
    parser.add_argument(
        "--min-market-cap",
        type=float,
        default=DEFAULT_MIN_MARKET_CAP_YI,
        help=f"最小总市值（亿元，默认 {DEFAULT_MIN_MARKET_CAP_YI:g}）",
    )
    parser.add_argument(
        "--max-stale-days",
        type=int,
        default=MAX_STALE_CALENDAR_DAYS,
        help=f"最新 K 线允许滞后的自然日数（默认 {MAX_STALE_CALENDAR_DAYS}）",
    )
    parser.add_argument(
        "--require-market-cap",
        action="store_true",
        help="市值缺失时直接剔除（默认仅计数、不剔除）",
    )
    parser.add_argument(
        "--disable-industry-screen",
        action="store_false",
        dest="enable_industry_screen",
        help="禁用分行业财务筛选（默认已启用）",
    )
    parser.add_argument(
        "--no-save", action="store_true", help="只打印结果，不写快照文件"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """命令行入口：构建并保存前置股票池快照。"""
    args = parse_args(argv)
    date_str = args.date or expected_trading_day()
    rules = UniverseRules(
        min_market_cap_yi=args.min_market_cap,
        max_stale_calendar_days=args.max_stale_days,
        require_market_cap=args.require_market_cap,
        enable_industry_screen=args.enable_industry_screen,
    )

    logger.info(f"🚦 构建前置股票池，日期={date_str}，市值下限={rules.min_market_cap_yi:g}亿")
    snapshot = build_universe(date_str, rules=rules)
    if not snapshot["universe"]:
        logger.error("❌ 股票池为空，请检查 K 线缓存与行情源")
        return 1
    if not args.no_save:
        save_universe(snapshot)
    return 0


if __name__ == "__main__":
    sys.exit(main())
