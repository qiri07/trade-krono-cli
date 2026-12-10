"""akshare 批量数据源（从 fetch_reference_data.py 拆分）。

包含 _fetch_akshare_all_metadata、_enrich_metadata_serial、_fetch_metadata_urllib。
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import cast

from loguru import logger

from .models import _normalize_ticker_row, _StockMetadata


def _get_metadata_file() -> Path:
    """获取 metadata.json 路径（兼容测试隔离，与 get_cache_db_path 同模式）。"""
    try:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        settings = get_settings()
        return Path(settings.cache_dir) / "metadata.json"
    except Exception as e:
        logger.warning(f"⚠️  获取 metadata 路径失败: {e}，使用默认路径")
        return Path("outputs/cache/metadata.json")


# ════════════════════════════════════════════════════════════════════════════════
# akshare 批量获取股票元数据（名称 + PE/PB + 总市值 + 行业 + 上市日期）
# ════════════════════════════════════════════════════════════════════════════════


def _fetch_akshare_all_metadata() -> dict[str, _StockMetadata]:
    """用 akshare 批量获取所有 A 股的名称、PE/PB、总市值、行业、上市日期。

    单次 HTTP 请求即可获取全量 A 股行情（约 5900 只），耗时约 77 秒，
    避免逐个调用 provider 导致 baostock/tonghuashun 会话卡死。
    行业、总市值、上市日期通过并行调用 stock_individual_info_em 补全。

    Returns:
        {归一化 ticker: metadata dict}，失败时返回空 dict。
    """
    try:
        import akshare as ak  # noqa: PLC0415

        # 1) 批量获取行情（名称、PE/PB、股息率）；接口偶发空返回/空 PE 列，重试一次
        df = None
        for attempt in range(2):
            try:
                df = ak.stock_zh_a_spot_em()
                if df is not None and not df.empty:
                    break
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"⚠️  stock_zh_a_spot_em 第 {attempt + 1} 次失败: {exc}")
            df = None
        if df is None or df.empty:
            raise RuntimeError("stock_zh_a_spot_em 连续两次无有效返回")
        logger.info(f"✅ akshare 批量获取股票行情: {len(df)} 只")

        base_meta: dict[str, _StockMetadata] = {}

        for _, row in df.iterrows():
            code = str(row["代码"]).strip()
            name = str(row["名称"]).strip()
            meta = _normalize_ticker_row(
                code,
                name,
                row.get("市盈率-动态"),
                row.get("市净率"),
                source="akshare",
                dividend_yield_raw=row.get("股息率") or row.get("股息率TTM"),
            )
            if meta is None:
                continue
            base_meta[meta["ticker"]] = meta

        logger.info(f"✅ akshare 基础元数据映射完成: {len(base_meta)} 只")

        # PE/PB 填充率检查：批量接口偶发返回空 PE 列（数据源问题），
        # 填充率过低时用 urllib 直连 push2 补 PE/PB，避免 metadata.json 全空
        pe_filled = sum(1 for m in base_meta.values() if m.get("pe_ttm") is not None)
        if base_meta and pe_filled / len(base_meta) < 0.5:
            logger.warning(
                f"⚠️  akshare 批量接口 PE 填充率仅 "
                f"{pe_filled}/{len(base_meta)}，urllib 降级补 PE/PB"
            )
            try:
                fallback = _fetch_metadata_urllib()
                merged = 0
                for tk, fb in fallback.items():
                    target = base_meta.get(tk)
                    if target is None:
                        continue
                    if fb.get("pe_ttm") is not None:
                        target["pe_ttm"] = fb["pe_ttm"]
                        merged += 1
                    if fb.get("pb") is not None:
                        target["pb"] = fb["pb"]
                logger.info(f"✅ urllib 补全 PE/PB: {merged} 只")
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"urllib 补 PE/PB 失败: {exc}")

        # 2) 串行获取行业、总市值、上市日期（stock_individual_info_em）
        # 仅对 base_meta 中的 ticker 串行补全（串行限流避免 API 限流）
        enriched = _enrich_metadata_serial(base_meta)

        logger.info(f"✅ akshare 元数据串行补全完成: {len(enriched)} 只")
        return enriched

    except Exception as e:
        logger.warning(
            f"⚠️  akshare 批量获取元数据失败: {e}，尝试 urllib 降级直连 push2.eastmoney.com"
        )
        return _fetch_metadata_urllib()


def _enrich_metadata_serial(base_meta: dict[str, _StockMetadata]) -> dict[str, _StockMetadata]:
    """串行调用 stock_individual_info_em 补全行业、总市值、上市日期。

    串行 + 0.3s 限流，避免 API 限流（20 并发曾导致连接挂起）。

    Args:
        base_meta: {ticker: 基础元数据}

    Returns:
        补全后的 {ticker: 完整元数据}
    """
    import akshare as ak  # noqa: PLC0415 - 函数内延迟导入，避免模块 import 时加载重型依赖

    tickers = list(base_meta.keys())
    total = len(tickers)
    logger.info(f"🔄 串行补全行业/总市值/上市日期: {total} 只（0.3s 限流）")

    def _fetch_one(ticker: str) -> tuple[str, dict | None]:
        """获取单只股票的详细信息。"""
        code = ticker.split(".", 1)[1]  # sh.600519 -> 600519
        try:
            df = ak.stock_individual_info_em(symbol=code)
            if df is None or len(df) == 0:
                return ticker, None
            # df 列: item, value
            info = dict(zip(df["item"], df["value"], strict=True))
            return ticker, {
                "industry": str(info.get("行业", "")).strip() or None,
                "market_cap": float(info.get("总市值", 0))
                if info.get("总市值") not in (None, "", "-")
                else None,
                "ipo_date": str(info.get("上市时间", "")).strip() or None,
            }
        except Exception as e:
            logger.debug(f"{ticker} 详细信息获取失败: {e}")
            return ticker, None

    enriched: dict[str, _StockMetadata] = {}
    completed = 0
    failed = 0

    for ticker in tickers:
        t, detail = _fetch_one(ticker)
        base = base_meta.get(ticker, {})
        if detail:
            merged = cast("_StockMetadata", {**base, **detail})
            name = base.get("name", "")
            merged["is_st"] = any(kw in name for kw in ("ST", "*ST", "退市"))
            enriched[ticker] = merged
        else:
            # 失败时不强制置 None：保留 base 中已有字段（未来 base 若带行业/市值/上市日期则不覆盖）
            merged = cast("_StockMetadata", {**base})
            merged["is_st"] = any(kw in base.get("name", "") for kw in ("ST", "*ST", "退市"))
            enriched[ticker] = merged
            failed += 1
        completed += 1
        if completed % 500 == 0 or completed == total:
            logger.info(f"  进度: {completed}/{total} (失败 {failed})")
        time.sleep(0.3)  # 串行限流：避免 API 限流

    return enriched


def _collect_metadata() -> dict[str, _StockMetadata]:
    """用 akshare 批量获取所有 A 股元数据（名称、PE/PB 等）。

    Returns:
        {ticker: 元数据 dict} 映射
    """
    return _fetch_akshare_all_metadata()


def _fetch_metadata_urllib() -> dict[str, _StockMetadata]:
    """用 urllib 直连东方财富 push2 接口，获取全量 A 股名称、PE/PB、总市值。

    当 akshare 的 requests 客户端被远程服务器拦截（RemoteDisconnected）时，
    作为降级方案。使用 push2.eastmoney.com（而非 82.push2.eastmoney.com），
    该域名在当前网络环境下可直连。

    分页拉取（pz=100），每页间隔短暂休眠避免频率限制，直到全部
    total 只股票获取完毕。

    Returns:
        {归一化 ticker: metadata dict}，失败时返回空 dict。
    """
    base = "https://push2.eastmoney.com/api/qt/clist/get"
    base_params = {
        "po": "1",
        "np": "1",
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": "2",
        "invt": "2",
        "fid": "f12",
        "fs": "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23",
        "fields": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f13,f14,f15,f16,f17,f18,f20,f21,f23,f24,f25,f22,f11,f62,f128,f136,f115,f152",
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://quote.eastmoney.com/",
    }
    ctx = ssl.create_default_context()

    result: dict[str, _StockMetadata] = {}
    pn = 1
    max_retries = 3
    while True:
        params = dict(base_params)
        params["pn"] = str(pn)
        params["pz"] = "100"
        url = base + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)  # noqa: S310 - 仅访问配置中的可信 HTTP API

        fetched = False
        for attempt in range(max_retries):
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:  # noqa: S310 - URL 来源受控
                    data = json.loads(resp.read().decode("utf-8"))
                fetched = True
                break
            except Exception as e:
                if attempt < max_retries - 1:
                    logger.debug(f"⚠️  urllib 第 {pn} 页第 {attempt + 1} 次尝试失败: {e}，重试中")
                    time.sleep(1.0 * (attempt + 1))
                else:
                    logger.warning(f"⚠️  urllib 第 {pn} 页多次重试后仍失败: {e}")
                    break

        if not fetched:
            break

        diff = data.get("data", {}).get("diff", [])
        if not diff:
            break

        for row in diff:
            code = str(row.get("f12", "")).strip()
            name = str(row.get("f14", "")).strip()
            meta = _normalize_ticker_row(
                code,
                name,
                row.get("f9"),
                row.get("f23"),
                source="eastmoney",
                dividend_yield_raw=None,
                industry=None,
                ipo_date=None,
                out_date=None,
                is_st=False,
            )
            if meta is None:
                continue
            result[meta["ticker"]] = meta

        total = data.get("data", {}).get("total", 0)
        if len(result) >= total:
            break
        pn += 1
        # 同 akshare：分页间短暂休眠，避免触发东方财富频率限制
        time.sleep(0.6)

    logger.info(f"✅ urllib 元数据映射完成: {len(result)} 只")
    return result
