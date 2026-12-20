"""scripts.fill_missing_tushare — 使用 tushare 接口补齐缺失数据。

补齐两类数据：
1. 元数据（industry / ipo_date / name / area / out_date / is_st）：
   调用 ``pro_api().stock_basic()`` 一次即可获取全市场全部股票的静态字段。
   该接口限流 **1 次/小时**，脚本内做失败降级与明确提示。
2. K 线（日线）：
   调用 ``pro_bar(adj=None)`` 补齐指定股票的日线。
   ``adj=None`` 不触发 ``adj_factor``，避开其 1 次/分钟的限流；
   代价是返回不复权数据，适合补齐缺失、不参与复权比较。

环境变量：需要 ``TUSHARE_TOKEN``（由 .env / load_dotenv 自动加载，仅 ``--metadata``/``--all`` 需要）。

用法::

    uv run python scripts/fill_missing_tushare.py --metadata          # 补齐全市场元数据（tushare stock_basic，1 次/小时）
    uv run python scripts/fill_missing_tushare.py --metadata-fallback # 补齐全市场元数据（baostock + clist，不调用 tushare）
    uv run python scripts/fill_missing_tushare.py --kline             # 补齐缺今日数据的 A 股 K 线
    uv run python scripts/fill_missing_tushare.py --kline --tickers sh.600519,sz.000858
    uv run python scripts/fill_missing_tushare.py --all               # 元数据 + K 线（优先 tushare）

当 tushare stock_basic 触发 1 次/小时 限流不可用时，使用 ``--metadata-fallback``：
它通过 baostock（query_stock_basic / query_stock_industry）补齐
name / ipo_date / out_date / industry，再用东方财富 clist（f12/f14/f9/f23）
补齐 name / pe_ttm / pb，合并进已有 metadata.json 且不覆盖已有非空字段。
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts._utils import get_provider_chain, get_sqlite_conn  # noqa: E402
from scripts._utils.kline_share import merge_with_cached  # noqa: E402
from scripts.fill_missing.cli import _is_eligible_ticker  # noqa: E402
from scripts.fill_missing.constants import INCREMENTAL_LOOKBACK_DAYS  # noqa: E402
from scripts.fill_missing.dates import get_expected_date  # noqa: E402
from scripts.fill_missing.fetch import fetch_today_incremental  # noqa: E402
from trade_krono_cli.bs_session import _ensure_bs_login  # noqa: E402
from trade_krono_cli.cache import get_cache  # noqa: E402
from trade_krono_cli.data_providers.factory import get_data_factory  # noqa: E402

METADATA_FILE = Path("outputs/cache/metadata.json")

# 东方财富 clist 批量行情接口（push2.eastmoney.com 当前环境下可直连）：
# f12=代码, f14=名称, f9=市盈率-动态, f23=市净率；
# fs 覆盖沪主板/科创板/深主板/中小/创业板，不含北交所与指数。
_CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
_CLIST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://quote.eastmoney.com/",
}
_CLIST_PARAMS = {
    "po": "1",
    "np": "1",
    "ut": "bd1d9ddb04089700cf9c27f6f7426281",
    "fltt": "2",
    "invt": "2",
    "fid": "f12",
    "fs": "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23",
    "fields": "f12,f14,f9,f23",
    "pz": "100",
}


def _get_token() -> str:
    """从环境变量读取 TUSHARE_TOKEN。"""
    token = os.getenv("TUSHARE_TOKEN", "")
    if not token:
        msg = "TUSHARE_TOKEN 环境变量未设置，请在 .env 中配置"
        raise RuntimeError(msg)
    return token


def _init_tushare() -> Any:
    """初始化 tushare 并返回顶层模块对象。"""
    import tushare as ts  # type: ignore

    ts.set_token(_get_token())
    return ts


def _ts_code(ticker: str) -> str | None:
    """把内部 ticker（sh.600519）转为 tushare ts_code（600519.SH）。"""
    ticker = ticker.strip()
    if ticker.startswith("sh."):
        return f"{ticker[3:]}.SH"
    if ticker.startswith("sz."):
        return f"{ticker[3:]}.SZ"
    if ticker.startswith("bj."):
        return f"{ticker[3:]}.BJ"
    if ticker.endswith(".SH") or ticker.endswith(".SZ") or ticker.endswith(".BJ"):
        return ticker.upper()
    return None


def _internal_ticker(ts_code: str) -> str:
    """把 tushare ts_code（600519.SH）转回内部 ticker（sh.600519）。"""
    if ts_code.endswith(".SH"):
        return f"sh.{ts_code[:6]}"
    if ts_code.endswith(".SZ"):
        return f"sz.{ts_code[:6]}"
    if ts_code.endswith(".BJ"):
        return f"bj.{ts_code[:6]}"
    return ts_code


def _load_existing_metadata() -> dict[str, dict[str, Any]]:
    """读取现有 metadata.json；文件不存在或损坏时返回空 dict。"""
    try:
        return json.loads(METADATA_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"读取 metadata.json 失败，将全量重建: {e}")
        return {}


def _atomic_write_metadata(data: dict[str, dict[str, Any]]) -> None:
    """原子写入 metadata.json，保留不在本次结果中的旧 key。"""
    METADATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = METADATA_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, METADATA_FILE)
    logger.info(f"💾 metadata.json 已写入: {METADATA_FILE} ({len(data)} 条)")


def fill_metadata() -> dict[str, int]:
    """用 tushare stock_basic 批量补齐全市场元数据。

    单次调用返回全部上市股票的 ts_code/symbol/name/area/industry/list_date/delist_date。
    stock_basic 限流 1 次/小时，失败时返回错误计数并提示重试时间。

    Returns:
        {"updated": N, "skipped": M, "failed": 0/1}
    """
    ts = _init_tushare()
    pro = ts.pro_api()

    try:
        df = pro.stock_basic(
            exchange="",
            list_status="L",
            fields="ts_code,symbol,name,area,industry,list_date,delist_date",
        )
    except Exception as e:
        logger.error(f"tushare stock_basic 调用失败（可能触发 1 次/小时 限流）: {e}")
        return {"updated": 0, "skipped": 0, "failed": 1}

    if df is None or df.empty:
        logger.error("tushare stock_basic 返回空结果")
        return {"updated": 0, "skipped": 0, "failed": 1}

    existing = _load_existing_metadata()
    updated = 0
    skipped = 0

    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code", ""))
        ticker = _internal_ticker(ts_code)
        name = str(row.get("name", "")) if pd_notna(row.get("name")) else ""
        industry = str(row.get("industry")) if pd_notna(row.get("industry")) else None
        area = str(row.get("area")) if pd_notna(row.get("area")) else None
        list_date = str(row.get("list_date")) if pd_notna(row.get("list_date")) else None
        delist_date = str(row.get("delist_date")) if pd_notna(row.get("delist_date")) else None
        ipo_date = list_date[:10] if list_date else None
        out_date = delist_date[:10] if delist_date else None
        is_st = "ST" in name

        entry: dict[str, Any] = {
            "ticker": ticker,
            "name": name,
            "industry": industry,
            "area": area,
            "ipo_date": ipo_date,
            "out_date": out_date,
            "is_st": is_st,
            "source": "tushare",
        }
        # 保留已有字段（pe_ttm / pb / market_cap 等由其他来源维护）
        if ticker in existing and isinstance(existing[ticker], dict):
            for k, v in existing[ticker].items():
                if k not in entry or entry[k] in (None, ""):
                    entry[k] = v

        if existing.get(ticker) == entry:
            skipped += 1
        else:
            existing[ticker] = entry
            updated += 1

    _atomic_write_metadata(existing)
    logger.info(f"tushare 元数据补齐完成：updated={updated}, skipped={skipped}, total={len(existing)}")
    return {"updated": updated, "skipped": skipped, "failed": 0}


def _fetch_bs_basic() -> dict[str, dict[str, str | None]]:
    """baostock query_stock_basic 全量股票基础信息，仅保留 type=="1" 的股票（剔除指数）。

    返回 {ticker: {"name", "ipo_date", "out_date"}}，ticker 已是 sh.600000 格式。
    """
    _ensure_bs_login()
    import baostock as bs  # type: ignore

    rs = bs.query_stock_basic()  # type: ignore[union-attr]
    if rs.error_code != "0":  # type: ignore[union-attr]
        logger.warning(f"baostock query_stock_basic 失败: {rs.error_msg}")  # type: ignore[union-attr]
        return {}
    fields = list(rs.fields)  # type: ignore[union-attr]
    idx = {f: i for i, f in enumerate(fields)}

    def _cell(row: list[Any], name: str) -> str | None:
        i = idx.get(name)
        if i is None:
            return None
        v = row[i]
        return str(v) if v else None

    result: dict[str, dict[str, str | None]] = {}
    while rs.next():  # type: ignore[union-attr]
        row = rs.get_row_data()  # type: ignore[union-attr]
        if _cell(row, "type") != "1":
            continue
        code = _cell(row, "code")
        if not code:
            continue
        result[code] = {
            "name": _cell(row, "code_name"),
            "ipo_date": _cell(row, "ipoDate"),
            "out_date": _cell(row, "outDate"),
        }
    return result


def _fetch_bs_industry() -> dict[str, str]:
    """baostock query_stock_industry 全量行业分类，返回 {ticker: industry}。"""
    _ensure_bs_login()
    import baostock as bs  # type: ignore

    rs = bs.query_stock_industry()  # type: ignore[union-attr]
    if rs.error_code != "0":  # type: ignore[union-attr]
        logger.warning(f"baostock query_stock_industry 失败: {rs.error_msg}")  # type: ignore[union-attr]
        return {}
    fields = list(rs.fields)  # type: ignore[union-attr]
    idx = {f: i for i, f in enumerate(fields)}

    def _cell(row: list[Any], name: str) -> str | None:
        i = idx.get(name)
        if i is None:
            return None
        v = row[i]
        return str(v) if v else None

    result: dict[str, str] = {}
    while rs.next():  # type: ignore[union-attr]
        row = rs.get_row_data()  # type: ignore[union-attr]
        code = _cell(row, "code")
        industry = _cell(row, "industry")
        if code and industry:
            result[code] = industry
    return result


def _clist_ticker(code: str) -> str | None:
    """6 位裸证券代码转内部 ticker（sh./sz.），北交所等其他前缀返回 None。"""
    code = code.strip()
    if code.startswith("6"):
        return f"sh.{code}"
    if code.startswith("0") or code.startswith("3"):
        return f"sz.{code}"
    return None


def _clist_float(value: Any) -> float | None:
    """把 clist 返回的 f9/f23 安全转为 float；缺失或非法返回 None。"""
    if value in (None, "", "-", "None"):
        return None
    try:
        f = float(value)
    except (ValueError, TypeError):
        return None
    if f != f or abs(f) == float("inf"):
        return None
    return f


def _fetch_clist_metadata() -> dict[str, dict[str, Any]]:
    """东方财富 clist 批量拉取 f12/f14/f9/f23，返回 {ticker: {name, pe_ttm, pb}}。

    分页拉取（pz=100）直至全部 total 只股票，失败最多重试 3 次，分页间短暂休眠
    避免触发频率限制。
    """
    ctx = ssl.create_default_context()
    result: dict[str, dict[str, Any]] = {}
    pn = 1
    max_retries = 3
    while True:
        params = dict(_CLIST_PARAMS)
        params["pn"] = str(pn)
        url = _CLIST_URL + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=_CLIST_HEADERS)  # noqa: S310 - 仅访问配置中的可信行情 API

        fetched = False
        for attempt in range(max_retries):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:  # noqa: S310 - URL 来源受控
                    data = json.loads(resp.read().decode("utf-8"))
                fetched = True
                break
            except Exception as e:
                if attempt < max_retries - 1:
                    logger.debug(f"⚠️  clist 第 {pn} 页第 {attempt + 1} 次尝试失败: {e}，重试中")
                    time.sleep(1.0 * (attempt + 1))
                else:
                    logger.warning(f"⚠️  clist 第 {pn} 页多次重试后仍失败: {e}")
                    break

        if not fetched:
            break

        diff = data.get("data", {}).get("diff", [])
        if not diff:
            break
        for row in diff:
            ticker = _clist_ticker(str(row.get("f12", "")))
            if not ticker:
                continue
            result[ticker] = {
                "name": str(row.get("f14", "")).strip() or None,
                "pe_ttm": _clist_float(row.get("f9")),
                "pb": _clist_float(row.get("f23")),
            }

        total = data.get("data", {}).get("total", 0)
        if len(result) >= total:
            break
        pn += 1
        time.sleep(0.6)

    logger.info(f"✅ clist 元数据映射完成: {len(result)} 只")
    return result


def fill_metadata_fallback() -> dict[str, int]:
    """用 baostock + 东方财富 clist 补齐元数据（tushare stock_basic 限流兜底）。

    1. baostock query_stock_basic()：code / code_name / ipoDate / outDate / type / status，
       仅保留 type=="1" 的股票，补全 name / ipo_date / out_date。
    2. baostock query_stock_industry()：补全 industry（证监会行业分类，如 J66货币金融服务）。
    3. 东方财富 clist：批量返回 f12/f14/f9/f23，补全 name / pe_ttm / pb。
    4. 合并进已有 metadata.json：已有非空字段不覆盖，仅填充缺失字段；source 未填写时
       标记为 baostock / eastmoney。

    Returns:
        {"updated": N, "skipped": M, "failed": 0/1}
    """
    existing = _load_existing_metadata()
    before = dict(existing)

    failed = 0
    try:
        bs_basic = _fetch_bs_basic()
    except Exception as e:  # noqa: BLE001 - 任一渠道失败不应阻断整体补齐
        logger.warning(f"baostock 基础信息获取失败，跳过: {e}")
        bs_basic = {}
        failed = 1

    try:
        bs_industry = _fetch_bs_industry()
    except Exception as e:  # noqa: BLE001 - 任一渠道失败不应阻断整体补齐
        logger.warning(f"baostock 行业信息获取失败，跳过: {e}")
        bs_industry = {}
        failed = 1

    try:
        clist_meta = _fetch_clist_metadata()
    except Exception as e:  # noqa: BLE001 - 任一渠道失败不应阻断整体补齐
        logger.warning(f"clist 元数据获取失败，跳过: {e}")
        clist_meta = {}
        failed = 1

    all_tickers = set(existing) | set(bs_basic) | set(bs_industry) | set(clist_meta)
    for ticker in all_tickers:
        raw = existing.get(ticker)
        entry = dict(raw) if isinstance(raw, dict) else {}
        entry.setdefault("ticker", ticker)

        b = bs_basic.get(ticker, {})
        if b.get("name") and not entry.get("name"):
            entry["name"] = b["name"]
        if b.get("ipo_date") and not entry.get("ipo_date"):
            entry["ipo_date"] = b["ipo_date"]
        if b.get("out_date") and not entry.get("out_date"):
            entry["out_date"] = b["out_date"]
        ind = bs_industry.get(ticker)
        if ind and not entry.get("industry"):
            entry["industry"] = ind

        c = clist_meta.get(ticker, {})
        if c.get("name") and not entry.get("name"):
            entry["name"] = c["name"]
        if c.get("pe_ttm") is not None and entry.get("pe_ttm") is None:
            entry["pe_ttm"] = c["pe_ttm"]
        if c.get("pb") is not None and entry.get("pb") is None:
            entry["pb"] = c["pb"]

        name = entry.get("name", "")
        entry["is_st"] = bool(entry.get("is_st")) or any(kw in name for kw in ("ST", "*ST", "退市"))
        if not entry.get("source"):
            entry["source"] = "baostock" if bs_basic.get(ticker) else "eastmoney"

        existing[ticker] = entry

    _atomic_write_metadata(existing)

    updated = sum(1 for t in existing if existing[t] != before.get(t))
    skipped = sum(1 for t in existing if existing[t] == before.get(t))
    logger.info(
        f"元数据兜底补齐完成：updated={updated}, skipped={skipped}, total={len(existing)}, "
        f"baostock={len(bs_basic)}, industry={len(bs_industry)}, clist={len(clist_meta)}"
    )
    return {"updated": updated, "skipped": skipped, "failed": failed}


def pd_notna(value: Any) -> bool:
    """检查 pandas NaN 安全。"""
    try:
        import pandas as pd

        return not pd.isna(value)
    except Exception:
        return value is not None


def _to_kline_df(ts_code: str, df: pd.DataFrame) -> pd.DataFrame:
    """把 tushare pro_bar 结果转为缓存所需的 K 线 DataFrame。"""
    fresh = df.copy()
    fresh = fresh.rename(columns={"trade_date": "timestamps"})
    fresh["timestamps"] = pd.to_datetime(fresh["timestamps"], format="mixed")
    numeric_cols = ["open", "high", "low", "close", "vol", "amount"]
    for c in numeric_cols:
        if c in fresh.columns:
            fresh[c] = fresh[c].astype(float)
    # tushare vol 单位为手（100 股）、amount 单位为千元，换算为股 / 元
    if "vol" in fresh.columns:
        fresh["vol"] = fresh["vol"] * 100
    if "amount" in fresh.columns:
        fresh["amount"] = fresh["amount"] * 1000
    return fresh.sort_values("timestamps").reset_index(drop=True)


def fill_kline_for_tickers(
    tickers: list[str],
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, str]:
    """用 tushare pro_bar(adj=None) 补齐指定股票的 K 线。

    adj=None 避开 adj_factor 限流，返回不复权数据。

    Args:
        tickers: 内部 ticker 列表，如 ["sh.600519", "sz.000858"]。
        start_date: 开始日期（YYYY-MM-DD），缺省取预期最近交易日前 INCREMENTAL_LOOKBACK_DAYS 天。
        end_date: 结束日期（YYYY-MM-DD），缺省取预期最近交易日。

    Returns:
        {ticker: 状态描述}，如 {"sh.600519": "tushare 写入 30 条", "sh.600005": "无数据"}。
    """
    end = end_date or get_expected_date()
    start = (
        start_date
        or (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=INCREMENTAL_LOOKBACK_DAYS)).strftime(
            "%Y-%m-%d"
        )
    )

    ts = _init_tushare()
    cache = get_cache()
    results: dict[str, str] = {}

    for ticker in tickers:
        if not _is_eligible_ticker(ticker):
            results[ticker] = "跳过（ETF/北交所/不在范围内）"
            continue

        ts_code = _ts_code(ticker)
        if ts_code is None:
            results[ticker] = "跳过（无法转换 ts_code）"
            continue

        try:
            df = ts.pro_bar(ts_code=ts_code, start_date=start.replace("-", ""), end_date=end.replace("-", ""), adj=None)
        except Exception as e:
            logger.warning(f"tushare pro_bar 异常 {ticker}: {str(e)[:200]}")
            results[ticker] = f"异常：{str(e)[:80]}"
            continue

        if df is None or df.empty:
            results[ticker] = "无数据"
            continue

        fresh = _to_kline_df(ts_code, df)
        if fresh.empty:
            results[ticker] = "无有效行"
            continue

        combined = merge_with_cached(cache, ticker, fresh)
        cache.set_kline(
            ticker,
            combined["timestamps"].min().strftime("%Y-%m-%d"),
            combined["timestamps"].max().strftime("%Y-%m-%d"),
            "d",
            combined,
            ttl=0.0,
        )
        results[ticker] = f"tushare 写入 {len(combined)} 条 ({combined['timestamps'].min().date()}~{combined['timestamps'].max().date()})"
        logger.info(f"tushare K 线补齐 {ticker}: {results[ticker]}")

    return results


def fill_kline_fallback_for_tickers(
    tickers: list[str],
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, str]:
    """对 tushare 返回无数据的股票，使用工厂链中其他 provider 补齐 K 线。

    不违背「优先用 tushare」的原则：仅对 tushare 确实无数据的股票兜底，
    provider 链按默认优先级（akshare → tencent → mootdx → ...）尝试，tushare
    本身被跳过（已知无数据）。

    Args:
        tickers: 内部 ticker 列表，如 ["sh.600005", "sz.000016"]。
        start_date: 开始日期（YYYY-MM-DD），缺省取预期最近交易日前
            INCREMENTAL_LOOKBACK_DAYS 天。
        end_date: 结束日期（YYYY-MM-DD），缺省取预期最近交易日。

    Returns:
        {ticker: 状态描述}，如 {"sh.600005": "akshare 写入 10 条",
        "sh.601059": "全部 provider 失败：..."}。
    """
    factory = get_data_factory()
    results: dict[str, str] = {}

    for ticker in tickers:
        if not _is_eligible_ticker(ticker):
            results[ticker] = "跳过（ETF/北交所/不在范围内）"
            continue

        # 工厂链默认顺序：akshare → tencent → mootdx → tushare → ...
        # tushare 已知无数据，在此跳过，仅尝试其他 provider 作为兜底。
        provider_chain = [p for p in get_provider_chain(ticker) if p != "tushare"]
        if not provider_chain:
            results[ticker] = "跳过（无可用 fallback provider）"
            continue

        try:
            status, count, info = fetch_today_incremental(factory, ticker, provider_chain)
        except Exception as e:
            logger.warning(f"fallback K 线异常 {ticker}: {str(e)[:200]}")
            results[ticker] = f"异常：{str(e)[:80]}"
            continue

        if status == "failed":
            results[ticker] = f"全部 provider 失败：{info}"
            continue

        results[ticker] = f"{status} 写入 {count} 条 ({info})"
        logger.info(f"fallback K 线补齐 {ticker}: {results[ticker]}")

    return results


def get_missing_today_a_share_tickers() -> list[str]:
    """查出数据库中缺今日数据的实际 A 股 ticker 列表。"""
    from scripts.fill_missing.constants import CACHE_DB

    today = get_expected_date()
    conn = get_sqlite_conn(str(CACHE_DB))
    cur = conn.cursor()
    cur.execute(
        """
        SELECT DISTINCT ticker FROM kline_cache
        WHERE ticker NOT IN (
            SELECT DISTINCT ticker FROM kline_cache WHERE end >= ?
        )
        ORDER BY ticker
        """,
        (today,),
    )
    all_missing = [r[0] for r in cur.fetchall()]
    conn.close()
    return [
        t
        for t in all_missing
        if _is_eligible_ticker(t)
        and (t.startswith("sh.6") or t.startswith("sz.000") or t.startswith("sz.300"))
    ]


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="使用 tushare 接口补齐缺失数据（元数据 / K 线）")
    parser.add_argument("--metadata", action="store_true", help="补齐全市场元数据（stock_basic，1 次/小时）")
    parser.add_argument("--metadata-fallback", action="store_true", help="补齐全市场元数据（baostock + 东方财富 clist，不调用 tushare）")
    parser.add_argument("--kline", action="store_true", help="补齐 K 线（pro_bar adj=None，不复权，优先 tushare）")
    parser.add_argument("--kline-fallback", action="store_true", help="对 tushare 无数据的股票，用工厂链其他 provider 兜底补齐 K 线")
    parser.add_argument("--all", action="store_true", help="元数据 + K 线（优先 tushare）")
    parser.add_argument("--tickers", type=str, default=None, help="指定补 K 线的 ticker 列表，逗号分隔")
    parser.add_argument("--start-date", type=str, default=None, help="K 线开始日期 YYYY-MM-DD")
    parser.add_argument("--end-date", type=str, default=None, help="K 线结束日期 YYYY-MM-DD")
    args = parser.parse_args()

    if not (args.metadata or args.metadata_fallback or args.kline or args.kline_fallback or args.all):
        parser.print_help()
        return

    if args.metadata or args.all:
        print("=" * 60)
        print("📌 第一步：补齐全市场元数据（tushare stock_basic）")
        print("=" * 60)
        result = fill_metadata()
        print(f"结果：updated={result['updated']}, skipped={result['skipped']}, failed={result['failed']}")
        print()

    if args.metadata_fallback:
        print("=" * 60)
        print("📌 元数据兜底补齐（baostock + 东方财富 clist，不调用 tushare）")
        print("=" * 60)
        result = fill_metadata_fallback()
        print(f"结果：updated={result['updated']}, skipped={result['skipped']}, failed={result['failed']}")
        print()

    if args.kline or args.all:
        print("=" * 60)
        print("📌 第二步：补齐 K 线（tushare pro_bar adj=None）")
        print("=" * 60)
        if args.tickers:
            tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
        else:
            tickers = get_missing_today_a_share_tickers()
            print(f"发现缺今日数据的 A 股：{len(tickers)} 只 -> {tickers}")
        print()
        results = fill_kline_for_tickers(tickers, start_date=args.start_date, end_date=args.end_date)
        for ticker, status in results.items():
            print(f"  {ticker}: {status}")
        success = sum(1 for v in results.values() if v.startswith("tushare 写入"))
        print(f"\nK 线补齐完成：成功 {success}/{len(results)}")

    if args.kline_fallback or args.all:
        print("=" * 60)
        print("📌 第三步：K 线兜底补齐（工厂链其他 provider，跳过 tushare）")
        print("=" * 60)
        if args.tickers:
            tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
        else:
            tickers = get_missing_today_a_share_tickers()
            print(f"发现缺今日数据的 A 股：{len(tickers)} 只 -> {tickers}")
        print()
        fb_results = fill_kline_fallback_for_tickers(
            tickers, start_date=args.start_date, end_date=args.end_date
        )
        for ticker, status in fb_results.items():
            print(f"  {ticker}: {status}")
        fb_success = sum(1 for v in fb_results.values() if "写入" in v)
        print(f"\nK 线兜底补齐完成：成功 {fb_success}/{len(fb_results)}")


if __name__ == "__main__":
    main()
