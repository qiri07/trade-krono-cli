#!/usr/bin/env python3
"""白名单异常监控与告警脚本（持续跟踪版）。

对白名单（静态 + 巴菲特动态）逐只检查以下异常，命中则告警：
  1. PE < 0 或 PE > 50（估值异常）
  2. ST / *ST / 退市
  3. 经营现金流净额 < 1 亿元
  4. 停牌（近 30 个交易日成交量为 0 的天数 > 5，或最新 K 线滞后超 5 个自然日）
  5. 最新成交量为 0
  6. 涨停（最新涨幅 >= 9.5%）
  7. 跌停（最新跌幅 <= -9.5%）
  8. PB 异常（PB < 0 或 PB > 100）
  9. ROE 为负（近年 ROE 中位数 < 0，即持续亏损）
  10. 资产负债率过高（> 80%）
  11. 流动性不足（近 20 日日均成交额 < 5000 万元）
  12. 市值过小（总市值 < 20 亿元）

以上全部归入“白名单告警级别”。结果输出到日志，与上次运行状态对比
后标记“新增 / 已恢复”，并通过飞书 text 模式推送告警消息。

数据来源优先使用本地缓存（pipeline_cache.db 的 financial_cache / kline_cache /
metadata.json），现金流如缓存缺失则回退到同花顺 fuyao 实时接口。

用法::
    uv run python scripts/whitelist_alert.py
    uv run python scripts/whitelist_alert.py --date 2026-12-04
    uv run python scripts/whitelist_alert.py --tickers "600519,000858"
    uv run python scripts/whitelist_alert.py --no-push   # 仅输出，不推送飞书
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 确保仓库根在 sys.path 中（供直接 python scripts/whitelist_alert.py 使用）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import requests
from loguru import logger

from scripts._utils import (
    ST_NAME_KEYWORDS_MINIMAL,
    get_cache_db_path,
    get_sqlite_conn,
    is_bse_or_hk,
    is_st_name,
    load_metadata_index,
)
from scripts._utils.kline_share import get_kline_cached
from scripts._utils.ticker import normalize_ticker_key
from scripts.daily_analysis.names import _get_stock_name
from scripts.daily_analysis.whitelist import _get_merged_whitelist
from scripts.feishu_utils import push_feishu
from trade_krono_cli.bs_session import query_stock_industry
from trade_krono_cli.cli_commands._core_helpers import _load_env

# ── 告警阈值 ──────────────────────────────────────────────────────────────
PE_MIN: float = 0.0
PE_MAX: float = 50.0
PB_MAX: float = 100.0
DEBT_TO_ASSET_MAX: float = 80.0  # 资产负债率上限（%）
CASH_FLOW_MIN_YI: float = 1.0  # 经营现金流净额下限（亿元）
LIMIT_UP_PCT: float = 9.5  # 涨停涨幅阈值（%）
LIMIT_DOWN_PCT: float = -9.5  # 跌停跌幅阈值（%）
MIN_AVG_AMOUNT_20D_YI: float = 50.0  # 近 20 日日均成交额下限（亿元）
MIN_MARKET_CAP_YI: float = 20.0  # 总市值下限（亿元）
SUSPENSION_MAX_DAYS_30D: int = 5
MAX_STALE_CALENDAR_DAYS: int = 5

# 申万一级行业中属于金融类的证监会行业代码前缀：
# J66 货币金融服务（银行）、J67 资本市场服务（证券）、
# J68 保险业（保险）、J69 其他金融业（非银行金融/综合金融）
# 证监会 J 类（金融业）对应申万一级行业中的金融类，负债率天然较高，
# 不纳入「资产负债率 > 80%」告警。
FINANCIAL_INDUSTRY_PREFIXES: tuple[str, ...] = ("J66", "J67", "J68", "J69")

# 兜底：已知金融股（证监会 J 类金融业）代码集合。
# baostock 行业查询可能返回 None 或非 J 开头代码时，用此集合避免金融股
# 被误按资产负债率 > 80% 告警。格式 sh./sz. + 6 位代码，与 normalize_ticker_key 输出一致。
_KNOWN_FINANCIAL_TICKERS: frozenset[str] = frozenset(
    {
        "sh.600000",  # 浦发银行
        "sh.600036",  # 招商银行
        "sh.601166",  # 兴业银行
        "sh.601318",  # 中国平安
        "sh.601658",  # 邮储银行
        "sh.601985",  # 中信银行
        "sh.601988",  # 中国银行
        "sh.600030",  # 中信证券
        "sh.601702",  # 华泰证券
        "sz.000001",  # 平安银行
    }
)

# 金融相关名称关键词，作为兜底的二级判断（谨慎：仅用于明显金融特征）
_FINANCIAL_NAME_KEYWORDS: tuple[str, ...] = ("银行", "保险", "证券", "信托", "金融", "租赁")

_FUYAO_BASE = "https://fuyao.aicubes.cn"
_FUYAO_HEADERS = {
    "X-api-key": (
        os.getenv("HITHINK_FINANCE_API_KEY", "")
        or os.getenv("FUYAO_API_KEY", "")
    ).strip(),
}

# 状态文件：记录上次运行的告警快照，用于做新增/已恢复对比
STATE_FILE = Path("outputs/results/whitelist_alert_state.json")

_CST = timezone(timedelta(hours=8))


@dataclass
class StockAlert:
    """单只股票的告警结果。"""

    ticker: str
    name: str
    alerts: list[str] = field(default_factory=list)
    pe: float | None = None
    pb: float | None = None
    roe: float | None = None
    debt_to_asset: float | None = None
    cash_flow_yi: float | None = None
    pct_change: float | None = None
    close: float | None = None
    avg_amount_20d_yi: float | None = None
    market_cap_yi: float | None = None
    suspended: bool = False
    volume_zero: bool = False
    limit_up: bool = False
    limit_down: bool = False
    industry_code: str | None = None  # 证监会行业代码（如 J66 货币金融服务）
    is_financial: bool = False  # 是否为金融行业（申万一级行业金融类）
    change: str = ""

    @property
    def has_alert(self) -> bool:
        return bool(self.alerts)


def _now_str() -> str:
    """返回北京时间字符串。"""
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_ticker(code: str) -> str:
    """把白名单中的裸代码/带前缀代码统一为 sh./sz. 格式，供 K 线查找使用。"""
    return normalize_ticker_key(code)


def _to_thscode(code: str) -> str:
    """把 6 位裸代码转为同花顺 thscode 格式（SH.600000 / SZ.000001）。"""
    norm = normalize_ticker_key(code)
    if norm.startswith("sh."):
        return f"SH.{norm[3:]}"
    if norm.startswith("sz."):
        return f"SZ.{norm[3:]}"
    return norm


def _get_name(ticker: str) -> str:
    """获取股票名称，优先本地缓存，缺失返回空字符串。"""
    return _get_stock_name(ticker)


# ── 行业分类（申万一级行业分流）─────────────────────────────────────────
_industry_cache: dict[str, str | None] = {}
_industry_lock = threading.Lock()


def _write_industry_to_cache(ticker: str, industry_code: str) -> None:
    """把行业代码回写到 financial_cache 的最新一行（仅在已有记录时更新，不插入空壳行）。"""
    db_path = get_cache_db_path()
    conn = get_sqlite_conn(db_path)
    try:
        row = conn.execute(
            "SELECT data, date FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (ticker,),
        ).fetchone()
        if not row:
            return
        data, date_str = row
        if data is not None:
            try:
                payload = json.loads(data)
            except (json.JSONDecodeError, TypeError):
                payload = {}
        else:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload["industry"] = industry_code
        conn.execute(
            "UPDATE financial_cache SET data=? WHERE ticker=? AND date=?",
            (json.dumps(payload, ensure_ascii=False), ticker, date_str),
        )
        conn.commit()
    finally:
        conn.close()


def _get_industry_code(ticker: str) -> str | None:
    """查询行业代码。缓存缺失时调 baostock 并回写财务缓存。

    带进程级缓存，避免同一轮流程中重复网络查询。
    带线程锁，避免多线程并发时重复调用 baostock 或写入竞态。
    返回如 "J66"、"J67"、"J68"、"J69" 等，缺失返回 None。
    """
    with _industry_lock:
        if ticker in _industry_cache:
            return _industry_cache[ticker]

    # 缓存缺失，调 baostock（复用 bs_session 的登录与限速管理）。
    # 网络 IO 不持锁，避免阻塞其他线程。
    code = query_stock_industry(ticker)

    with _industry_lock:
        # 双重检查：另一线程可能在此期间已写入缓存
        if ticker not in _industry_cache:
            if code:
                _write_industry_to_cache(ticker, code)
            _industry_cache[ticker] = code
    return code


def _is_financial_industry(industry_code: str | None) -> bool:
    """判断是否为金融行业（申万一级行业金融类）。

    证监会行业 J 类（金融业）对应申万一级行业中的银行、证券、保险、
    非银行金融、综合金融，负债率天然较高，不纳入资产负债率告警。
    """
    if not industry_code:
        return False
    return any(industry_code.startswith(p) for p in FINANCIAL_INDUSTRY_PREFIXES)


def _is_financial_by_fallback(
    ticker: str, name: str, industry_code: str | None
) -> bool:
    """金融股兜底判断。

    若 baostock 行业查询缺失/非 J 类，但通过已知代码或名称关键词仍可
    判定为金融股，则返回 True，避免金融股误按资产负债率 > 80% 告警。
    仅作为行业查询失效时的二级保险，不替代正常行业代码判断。
    """
    if _is_financial_industry(industry_code):
        return True
    if ticker in _KNOWN_FINANCIAL_TICKERS:
        return True
    return any(kw in name for kw in _FINANCIAL_NAME_KEYWORDS)


def _is_st(ticker: str, metadata: dict[str, dict[str, object]]) -> bool:
    """判断是否为 ST / *ST / 退市股票。

    优先读元数据 is_st 标记，缺失时按名称关键词匹配。
    """
    meta = metadata.get(ticker)
    if not meta:
        bare = ticker.split(".")[-1] if "." in ticker else ticker
        meta = metadata.get(bare, {})
    if not isinstance(meta, dict):
        meta = {}
    if bool(meta.get("is_st")):
        return True
    name = meta.get("name") or _get_name(ticker)
    return isinstance(name, str) and is_st_name(name, ST_NAME_KEYWORDS_MINIMAL)


def _safe_float(v) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
        if f != f or abs(f) == float("inf"):
            return None
        return f
    except (ValueError, TypeError):
        return None


def _load_financial(
    ticker: str,
) -> tuple[dict[str, float | None], str | None]:
    """从 financial_cache 读取最新一期财务指标；缺失/过期返回空 dict。

    返回 (财务指标 dict, industry 字符串或 None)。
    财务指标字段：pe_ttm, pb, roe_median_5y_10y, debt_to_asset
    """
    db_path = get_cache_db_path()
    conn = get_sqlite_conn(db_path)
    try:
        row = conn.execute(
            "SELECT data, created, ttl FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            (ticker,),
        ).fetchone()
    finally:
        conn.close()
    if not row or row[0] is None:
        return {}, None
    data, created, ttl = row
    try:
        payload = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return {}, None
    if not isinstance(payload, dict):
        return {}, None
    # 行业分类变动频率极低，即使财务数据已过期仍尽量返回 industry，
    # 避免每次运行都重新调 baostock 查询行业。
    industry = payload.get("industry")
    industry_str: str | None = industry if isinstance(industry, str) else None
    if ttl < 0 or (ttl > 0 and time.time() - created > ttl):
        return {}, industry_str
    return {
        "pe_ttm": _safe_float(payload.get("pe_ttm")),
        "pb": _safe_float(payload.get("pb")),
        "roe": _safe_float(payload.get("roe_median_5y_10y")),
        "debt_to_asset": _safe_float(payload.get("debt_to_asset")),
    }, industry_str


def _check_pe(ticker: str) -> float | None:
    """从 financial_cache 读取最新一期 PE(TTM)；缺失/过期返回 None。"""
    fin, _ = _load_financial(ticker)
    return fin.get("pe_ttm")


def _check_cash_flow(thscode: str) -> float | None:
    """通过同花顺 fuyao 实时接口获取最新一期经营现金流净额（亿元）。

    返回值单位：亿元。接口异常或无 API Key 时返回 None。
    """
    if not _FUYAO_HEADERS["X-api-key"]:
        return None
    try:
        resp = requests.get(
            f"{_FUYAO_BASE}/api/a-share/financials/cash-flow-statements",
            params={"thscode": thscode, "period": "annual", "limit": 1},  # type: ignore[arg-type]
            headers=_FUYAO_HEADERS,
            timeout=15,
        )
        data = resp.json()
        if data.get("code") != 0:
            return None
        items = data.get("data", {}).get("item", [])
        if not items:
            return None
        val = _safe_float(items[0].get("act_cash_flow_net"))
        if val is None:
            return None
        # act_cash_flow_net 单位为元，换算为亿元
        return val / 100_000_000.0
    except Exception as e:  # noqa: BLE001
        logger.debug(f"{thscode} 现金流查询失败: {e}")
        return None


def _check_price_and_kline(
    ticker: str, date_str: str | None = None
) -> tuple[float | None, float | None, bool, bool, bool, bool]:
    """从 K 线缓存读取价格、涨跌幅、停牌、成交量为零等信息。

    返回 (close, pct_change, suspended, volume_zero, limit_up, limit_down)。

    - suspended: 近 30 个交易日成交量为 0 的天数 > 5，或最新 K 线滞后超 5 个自然日
    - volume_zero: 最新一根 K 线成交量为 0
    - limit_up: 最新涨幅 >= LIMIT_UP_PCT
    - limit_down: 最新跌幅 <= LIMIT_DOWN_PCT
    """
    df = get_kline_cached(ticker, date_str=date_str)
    if df is None or df.empty:
        return None, None, False, False, False, False

    if "close" not in df.columns or "volume" not in df.columns:
        return None, None, False, False, False, False

    close_series = df["close"].astype("float64")
    volume_series = df["volume"].astype("float64")

    close = float(close_series.iloc[-1])
    volume_zero = float(volume_series.iloc[-1]) == 0.0

    # 涨跌幅
    pct_change: float | None = None
    limit_up = False
    limit_down = False
    if len(close_series) >= 2:
        prev_close = float(close_series.iloc[-2])
        if prev_close > 0:
            pct_change = (close - prev_close) / prev_close * 100.0
            if pct_change >= LIMIT_UP_PCT:
                limit_up = True
            elif pct_change <= LIMIT_DOWN_PCT:
                limit_down = True

    # 停牌：近 30 个交易日成交量为 0 的天数
    suspension_days = int((volume_series.tail(30) == 0.0).sum())
    suspended = suspension_days > SUSPENSION_MAX_DAYS_30D

    # 最新 K 线滞后判定
    ts_col = "timestamps" if "timestamps" in df.columns else ("date" if "date" in df.columns else None)
    if ts_col is not None:
        latest_date = pd.Timestamp(df[ts_col].iloc[-1]).to_pydatetime()
        if latest_date.tzinfo is None:
            latest_date = latest_date.replace(tzinfo=_CST)
        now = datetime.now(_CST)
        if (now - latest_date).days > MAX_STALE_CALENDAR_DAYS:
            suspended = True

    return close, pct_change, suspended, volume_zero, limit_up, limit_down


def _check_liquidity_and_market_cap(
    ticker: str,
) -> tuple[float | None, float | None]:
    """从 metadata / hk_metadata 读取近 20 日日均成交额与总市值（亿元）。"""
    metadata = load_metadata_index(include_non_astock=True)
    meta = metadata.get(ticker)
    if not meta:
        bare = ticker.split(".")[-1] if "." in ticker else ticker
        meta = metadata.get(bare, {})
    if not isinstance(meta, dict):
        meta = {}

    avg_amount = _safe_float(meta.get("turnover_20d_avg"))  # 元
    avg_amount_yi = (avg_amount / 100_000_000.0) if avg_amount is not None else None

    market_cap = _safe_float(meta.get("market_cap"))  # 已是亿元
    return avg_amount_yi, market_cap


def _load_previous_state() -> dict[str, dict]:
    """加载上次运行的告警状态快照。"""
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_state(results: dict[str, dict]) -> None:
    """保存本次运行的告警状态快照。"""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


def _diff_state(
    current: dict[str, dict], previous: dict[str, dict]
) -> dict[str, str]:
    """对比当前与上次状态，返回 {ticker: change}。

    change 取值：
      - "new"：本次新增告警（上次无）
      - "resolved"：上次有告警，本次已恢复（当前无告警）
      - "persisted"：两次都有告警
      - "clean"：两次都无告警
      - "unchanged"：两次都有告警且告警内容一致（视为无变化）
    """
    changes: dict[str, str] = {}
    all_tickers = set(current) | set(previous)
    for ticker in all_tickers:
        cur = current.get(ticker, {})
        prev = previous.get(ticker, {})
        cur_alerts = set(cur.get("alerts", []))
        prev_alerts = set(prev.get("alerts", []))
        cur_has = bool(cur_alerts)
        prev_has = bool(prev_alerts)

        if cur_has and not prev_has:
            changes[ticker] = "new"
        elif prev_has and not cur_has:
            changes[ticker] = "resolved"
        elif cur_has and prev_has:
            changes[ticker] = "unchanged" if cur_alerts == prev_alerts else "persisted"
        else:
            changes[ticker] = "clean"
    return changes


def analyze_whitelist(
    tickers_str: str | None = None,
    date_str: str | None = None,
    *,
    check_cash_flow: bool = True,
) -> dict[str, StockAlert]:
    """对白名单逐只做异常检测，返回 {ticker: StockAlert}。

    Parameters
    ----------
    tickers_str : str | None
        逗号分隔的股票代码；None 时使用合并白名单（静态 + 巴菲特动态）。
    date_str : str | None
        分析日期，用于 K 线截断；None 时不截断。
    check_cash_flow : bool
        是否调用实时接口查询现金流（需 API Key，无则跳过）。
    """
    _load_env()

    raw = tickers_str or _get_merged_whitelist()
    codes = [c.strip() for c in raw.split(",") if c.strip()]
    # 剔除北交所/港股（白名单分析只关注 A 股主板/创业板/科创板）
    codes = [c for c in codes if not is_bse_or_hk(c)]

    metadata = load_metadata_index()

    results: dict[str, StockAlert] = {}
    financial_skipped: list[str] = []  # 金融股中因行业原因跳过资产负债率检查的
    for code in codes:
        ticker = _normalize_ticker(code)
        name = _get_name(ticker)

        alerts: list[str] = []

        # ── 财务指标（来自 financial_cache） ──
        fin, industry_from_cache = _load_financial(ticker)
        pe = fin.get("pe_ttm")
        pb = fin.get("pb")
        roe = fin.get("roe")
        debt_to_asset = fin.get("debt_to_asset")

        # ── 行业分类（申万一级行业分流） ──
        # 优先使用缓存中的行业，缺失再调 baostock 并回写缓存；
        # baostock 查询失效时，再用兜底规则（已知代码/名称关键词）识别金融股，
        # 避免金融股误按资产负债率 > 80% 告警。
        industry_code = industry_from_cache or _get_industry_code(ticker)
        is_financial = _is_financial_by_fallback(ticker, name, industry_code)
        if is_financial:
            financial_skipped.append(ticker)

        # 1. PE 异常
        if pe is not None and (pe < PE_MIN or pe > PE_MAX):
            alerts.append(f"PE={pe:.2f} (超出[0, 50])")

        # 8. PB 异常
        if pb is not None and (pb < 0 or pb > PB_MAX):
            alerts.append(f"PB={pb:.2f} (异常: <0 或 >{PB_MAX:.0f})")

        # 9. ROE 为负（持续亏损）
        if roe is not None and roe < 0:
            alerts.append(f"ROE={roe:.2f}% (< 0, 亏损)")

        # 10. 资产负债率过高（仅非金融股检查；金融股负债率天然较高，不纳入此告警）
        if not is_financial and debt_to_asset is not None and debt_to_asset > DEBT_TO_ASSET_MAX:
            alerts.append(f"资产负债率={debt_to_asset:.2f}% (> {DEBT_TO_ASSET_MAX:.0f}%)")

        # 2. ST / *ST / 退市
        if _is_st(ticker, metadata):
            alerts.append("ST/*ST/退市")

        # 3. 经营现金流净额 < 1 亿元
        cash_flow_yi: float | None = None
        if check_cash_flow:
            thscode = _to_thscode(code)
            cash_flow_yi = _check_cash_flow(thscode)
            if cash_flow_yi is not None and cash_flow_yi < CASH_FLOW_MIN_YI:
                alerts.append(f"经营现金流净额={cash_flow_yi:.2f}亿 (< 1亿)")
            time.sleep(0.05)  # 避免过于频繁地调用实时接口

        # ── 行情/K 线指标 ──
        close, pct_change, suspended, volume_zero, limit_up, limit_down = (
            _check_price_and_kline(ticker, date_str=date_str)
        )

        # 6. 涨停
        if limit_up:
            alerts.append(f"涨停 (涨幅={pct_change:.2f}%)" if pct_change is not None else "涨停")

        # 7. 跌停
        if limit_down:
            alerts.append(f"跌停 (跌幅={pct_change:.2f}%)" if pct_change is not None else "跌停")

        # 4. 停牌、5. 最新成交量为 0
        if suspended:
            alerts.append("停牌")
        if volume_zero:
            alerts.append("最新成交量为0")

        # 11. 流动性不足、12. 市值过小
        avg_amount_yi, market_cap_yi = _check_liquidity_and_market_cap(ticker)
        if avg_amount_yi is not None and avg_amount_yi < MIN_AVG_AMOUNT_20D_YI:
            alerts.append(f"近20日日均成交额={avg_amount_yi:.2f}亿 (< {MIN_AVG_AMOUNT_20D_YI:.0f}亿)")
        if market_cap_yi is not None and market_cap_yi < MIN_MARKET_CAP_YI:
            alerts.append(f"总市值={market_cap_yi:.2f}亿 (< {MIN_MARKET_CAP_YI:.0f}亿)")

        results[ticker] = StockAlert(
            ticker=ticker,
            name=name,
            alerts=alerts,
            pe=pe,
            pb=pb,
            roe=roe,
            debt_to_asset=debt_to_asset,
            cash_flow_yi=cash_flow_yi,
            pct_change=pct_change,
            close=close,
            avg_amount_20d_yi=avg_amount_yi,
            market_cap_yi=market_cap_yi,
            suspended=suspended,
            volume_zero=volume_zero,
            limit_up=limit_up,
            limit_down=limit_down,
            industry_code=industry_code,
            is_financial=is_financial,
        )
        if alerts:
            logger.warning(f"🚨 告警 {ticker} {name}: {' | '.join(alerts)}")
        else:
            logger.debug(f"✅ 正常 {ticker} {name}")

    if financial_skipped:
        logger.info(
            f"ℹ️  金融股已跳过资产负债率检查（共 {len(financial_skipped)} 只）: "
            + ", ".join(financial_skipped)
        )

    return results


def build_report(results: dict[str, StockAlert]) -> str:
    """把检测结果渲染为可读文本报告。"""
    lines: list[str] = []
    lines.append(f"📋 白名单异常监控报告 — {_now_str()}")
    lines.append(f"共检查 {len(results)} 只股票")

    alert_stocks = {t: r for t, r in results.items() if r.has_alert}
    if alert_stocks:
        lines.append(f"⚠️ 异常股票 {len(alert_stocks)} 只：")
        for ticker in sorted(alert_stocks):
            r = alert_stocks[ticker]
            change_tag = f" [{r.change}]" if r.change else ""
            lines.append(
                f"  • {ticker} {r.name}{change_tag}: " + " | ".join(r.alerts)
            )
    else:
        lines.append("✅ 无异常，所有白名单股票均正常")

    # 简要分项统计
    pe_abnormal = [
        t for t, r in results.items() if r.pe is not None and (r.pe < PE_MIN or r.pe > PE_MAX)
    ]
    pb_abnormal = [
        t for t, r in results.items() if r.pb is not None and (r.pb < 0 or r.pb > PB_MAX)
    ]
    roe_negative = [t for t, r in results.items() if r.roe is not None and r.roe < 0]
    debt_high = [
        t
        for t, r in results.items()
        if r.debt_to_asset is not None
        and r.debt_to_asset > DEBT_TO_ASSET_MAX
        and not r.is_financial
    ]
    st_stocks = [t for t, r in results.items() if "ST/*ST/退市" in r.alerts]
    cf_abnormal = [
        t for t, r in results.items() if r.cash_flow_yi is not None and r.cash_flow_yi < CASH_FLOW_MIN_YI
    ]
    limit_up_stocks = [t for t, r in results.items() if r.limit_up]
    limit_down_stocks = [t for t, r in results.items() if r.limit_down]
    suspended = [t for t, r in results.items() if r.suspended]
    vol_zero = [t for t, r in results.items() if r.volume_zero]
    low_liquidity = [
        t for t, r in results.items() if r.avg_amount_20d_yi is not None and r.avg_amount_20d_yi < MIN_AVG_AMOUNT_20D_YI
    ]
    small_cap = [
        t for t, r in results.items() if r.market_cap_yi is not None and r.market_cap_yi < MIN_MARKET_CAP_YI
    ]

    lines.append("")
    lines.append("📊 分项统计：")
    lines.append(f"  PE异常(<0或>50)：{len(pe_abnormal)} 只 → {', '.join(pe_abnormal) or '无'}")
    lines.append(f"  PB异常(<0或>100)：{len(pb_abnormal)} 只 → {', '.join(pb_abnormal) or '无'}")
    lines.append(f"  ROE为负（亏损）：{len(roe_negative)} 只 → {', '.join(roe_negative) or '无'}")
    lines.append(f"  资产负债率>80%：{len(debt_high)} 只 → {', '.join(debt_high) or '无'}")
    financial_skip_list = [t for t, r in results.items() if r.is_financial]
    if financial_skip_list:
        lines.append(
            f"  资产负债率>80%（金融股跳过）：{len(financial_skip_list)} 只 → "
            + ", ".join(financial_skip_list)
        )
    lines.append(f"  ST/*ST/退市：{len(st_stocks)} 只 → {', '.join(st_stocks) or '无'}")
    lines.append(f"  经营现金流净额<1亿：{len(cf_abnormal)} 只 → {', '.join(cf_abnormal) or '无'}")
    lines.append(f"  涨停：{len(limit_up_stocks)} 只 → {', '.join(limit_up_stocks) or '无'}")
    lines.append(f"  跌停：{len(limit_down_stocks)} 只 → {', '.join(limit_down_stocks) or '无'}")
    lines.append(f"  停牌：{len(suspended)} 只 → {', '.join(suspended) or '无'}")
    lines.append(f"  最新成交量为0：{len(vol_zero)} 只 → {', '.join(vol_zero) or '无'}")
    lines.append(f"  流动性不足(<50亿/20日)：{len(low_liquidity)} 只 → {', '.join(low_liquidity) or '无'}")
    lines.append(f"  市值过小(<20亿)：{len(small_cap)} 只 → {', '.join(small_cap) or '无'}")

    return "\n".join(lines)


def push_alerts(results: dict[str, StockAlert]) -> bool:
    """通过飞书 text 模式推送告警报告。

    仅在存在异常时推送；无飞书 Webhook 配置时返回 False 并仅记录日志。
    """
    alert_stocks = {t: r for t, r in results.items() if r.has_alert}
    if not alert_stocks:
        logger.info("✅ 无异常，跳过飞书告警推送")
        return True

    content_lines: list[str] = [f"🚨 白名单异常告警 — {_now_str()}"]
    for ticker in sorted(alert_stocks):
        r = alert_stocks[ticker]
        change_tag = f" [{r.change}]" if r.change else ""
        content_lines.append(
            f"• {ticker} {r.name}{change_tag}: " + " | ".join(r.alerts)
        )
    content_lines.append("")
    content_lines.append(f"共 {len(alert_stocks)} 只异常，详见运行日志。")

    content = "\n".join(content_lines)
    ok = push_feishu(
        "text",
        content=content,
        title="白名单异常告警",
    )
    return ok


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="白名单异常监控与告警")
    parser.add_argument("--date", default=None, help="分析日期 YYYY-MM-DD，缺省不截断 K 线")
    parser.add_argument(
        "--tickers",
        default=None,
        help="股票代码（逗号分隔），缺省使用合并白名单（静态+巴菲特动态）",
    )
    parser.add_argument(
        "--no-cash-flow",
        action="store_true",
        help="不查询实时现金流（跳过条件3，避免调用外部接口）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送飞书，仅输出报告",
    )
    args = parser.parse_args()

    results = analyze_whitelist(
        tickers_str=args.tickers,
        date_str=args.date,
        check_cash_flow=not args.no_cash_flow,
    )

    # 与上次状态对比，标记新增/已恢复
    previous = _load_previous_state()
    current_serializable = {t: asdict(r) for t, r in results.items()}
    changes = _diff_state(current_serializable, previous)

    # 把 change 标记写回 StockAlert（供报告与推送使用）
    for ticker, change in changes.items():
        if ticker in results:
            results[ticker].change = change

    # 保存本次状态，供下次对比
    _save_state(current_serializable)

    # 输出报告
    report = build_report(results)
    logger.info(report)

    # 推送飞书
    if not args.no_push:
        ok = push_alerts(results)
        if ok:
            logger.info("✅ 飞书告警推送成功")
        else:
            logger.warning("⚠️ 飞书告警推送失败（可能未配置 Webhook）")


if __name__ == "__main__":
    main()
