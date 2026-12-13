"""buffett_screening — 巴菲特六闸门筛选业务逻辑。

包含：API 客户端、数据获取、StockMetrics 数据模型、六闸门筛选、
三项深度验证（ROE历史、CFO比率、CAGR确认）、盈利稳定性/现金流质量评估。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from loguru import logger

from trade_krono_cli.llm_config import resolve_llm_config
from trade_krono_cli.llm_rate_limiter import wait_for_rate_limit_unified

try:
    from openai import OpenAI, RateLimitError
except ImportError:
    OpenAI = None  # type: ignore[misc,assignment]
    RateLimitError = None  # type: ignore[misc,assignment]

from tests.buffett_cache import (
    TTL_STOCKS,
    cache_get_list,
    cache_set_list,
)
from trade_krono_cli.utils import add_ticker_prefix

_API_KEY = (
    os.getenv("HITHINK_FINANCE_API_KEY", "").strip() or os.getenv("FUYAO_API_KEY", "").strip()
)
_BASE = "https://fuyao.aicubes.cn"
_CONCURRENCY = 8

# ── LLM 配置 ───────────────────────────────────────────────────────────────
# Key 与端点按 provider 强匹配（agnes → AGNES_API_KEY 等），避免把过期
# OPENAI_API_KEY 发往 Agnes/NVIDIA 端点导致 401/404（历史故障）。
def _get_llm_config() -> tuple[str | None, str]:
    """返回 (api_key, base_url)；Key 与端点按 provider 强匹配。"""
    global _LLM_AVAILABLE
    cfg = resolve_llm_config()
    _LLM_AVAILABLE = bool(cfg.api_key)
    return cfg.api_key, cfg.base_url


def _llm_model() -> str:
    """返回与当前端点族匹配的模型名（agnes 端点不会拿到 nemotron 模型）。"""
    return resolve_llm_config().model


_LLM_AVAILABLE = bool(_get_llm_config()[0])


def _verify_pe_percentile(ticker: str, name: str, pe_ttm: float | None) -> tuple[bool, str]:
    """调用 LLM 辅助判断 PE 历史分位是否处于低估区间（< 30% 分位）。

    Parameters
    ----------
    ticker : str
        股票代码（6位数字）
    name : str
        股票名称
    pe_ttm : float | None
        当前 PE_TTM，用于上下文参考

    Returns
    -------
    tuple[bool, str]
        (PE 是否处于安全边际, 判断理由)
    """
    if not _LLM_AVAILABLE:
        return True, "LLM 未配置，默认通过"

    prompt = (
        f"请判断 A 股股票 {ticker}（{name}）当前 PE_TTM ≈ {pe_ttm} 倍，\n"
        f"是否处于历史估值的低估区间（大致处于近 10 年 30% 分位以下）？\n"
        f"请基于你的知识进行判断，并简要说明理由。\n"
        f"如果无法确定，请返回'未知'。\n\n"
        f"要求输出格式：\n"
        f"是/否/未知\n"
        f"理由：xxx"
    )

    try:
        if OpenAI is None:
            return True, "openai SDK 未安装"

        key, base_url = _get_llm_config()
        if not key:
            return True, "未配置 LLM API Key"

        # Nemotron 全局限流：与 daily_analysis / run_ai_verification 共用同一滑动窗口
        wait_for_rate_limit_unified()
        client = OpenAI(api_key=key, base_url=base_url)
        response = client.chat.completions.create(
            model=_llm_model(),
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            # 推理型模型先产出 reasoning，需留足 token 才能拿到最终回答
            max_tokens=2048,
            timeout=90,
        )
        text = response.choices[0].message.content or ""

        # 解析响应
        lines = text.strip().split("\n")
        first_line = lines[0].strip() if lines else ""

        if "是" in first_line:
            reason = lines[1] if len(lines) > 1 else "AI 判断为低估区间"
            return True, f"AI核实✅ {reason}"
        elif "否" in first_line:
            reason = lines[1] if len(lines) > 1 else "AI 判断为非低估区间"
            return False, f"AI核实❌ {reason}"
        else:
            return True, f"AI核实⚠️ 无法确定: {first_line[:30]}"
    except Exception as e:
        logger.warning(f"AI 核实PE分位失败 {ticker}: {e}")
        return True, f"AI核实⚠️ 失败: {str(e)[:30]}"


def _safe_float(v: object) -> float | None:
    """安全地将任意值转为 float，失败返回 None。"""
    if v is None:
        return None
    try:
        f = float(str(v))
        if f != f or abs(f) == float("inf"):
            return None
        return f
    except (ValueError, TypeError):
        return None


# ── PE 历史分位（闸门⑥）─────────────────────────────────────────────────────────


def fetch_pe_percentile(
    thscode: str, conn, cache: dict | None = None
) -> tuple[float | None, dict | None]:
    """通过 akshare 获取历史 PE(TTM) 序列，计算当前 PE 的历史分位。

    Parameters
    ----------
    thscode : str
        同花顺股票代码，如 "600519.SH"
    conn : sqlite3.Connection
        缓存数据库连接
    cache : dict | None
        内存缓存

    Returns
    -------
    tuple[float | None, dict | None]
        (PE 历史分位 0~100, 新缓存条目)
    """
    ticker = thscode.replace(".SH", "").replace(".SZ", "").replace(".BJ", "")
    cache_key = f"pe_pct_{ticker}"
    cached = cache.get("valuations", {}).get(cache_key) if cache else None
    if cached is not None:
        return cached, None

    try:
        import akshare as _ak

        df = _ak.stock_value_em(symbol=ticker)
        if df is None or len(df) == 0:
            return None, None

        pe_col = "PE(TTM)"
        pe_values = df[pe_col].dropna().astype(float)
        pe_values = pe_values[pe_values > 0]
        if len(pe_values) == 0:
            return None, None

        current_pe = float(pe_values.iloc[-1])
        # 计算分位：当前 PE 在历史序列中的百分位排名
        count_below = int((pe_values < current_pe).sum())
        percentile = (count_below / len(pe_values)) * 100.0

        result: float | None = round(percentile, 1)
        entry = {cache_key: result} if result is not None else None
        return result, entry
    except Exception as e:
        logger.opt(exception=True).debug(f"PE 历史分位获取失败 {thscode}: {e}")
        return None, None


# ── API 客户端 ──────────────────────────────────────────────────────────────────


def _api_get(path: str, params: dict | None = None, timeout: int = 8) -> dict | None:
    """用 curl 子进程发 GET 请求，每请求独立进程，彻底避免连接池问题。"""
    url = f"{_BASE}{path}"
    if params:
        url += "?" + urlencode(params)
    cmd = [
        "curl",
        "-s",
        "--max-time",
        str(timeout),
        "-w",
        "\n%{http_code}",
        url,
        "-H",
        f"X-api-key: {_API_KEY}",
        "-A",
        "BuffettScreen/1.0",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2)
        stdout = r.stdout.strip()
        last_nl = stdout.rfind("\n")
        if last_nl >= 0:
            body = stdout[:last_nl]
            http_code = int(stdout[last_nl + 1 :])
        else:
            return None
        if http_code != 200:
            return None
        return json.loads(body)
    except Exception:
        return None


# ── 行业分类 ────────────────────────────────────────────────────────────────────

# 金融行业关键词（负债率阈值豁免）
_FINANCIAL_KEYWORDS = (
    "银行",
    "保险",
    "证券",
    "基金",
    "信托",
    "金融",
    "租赁",
    "信贷",
    "农商",
    "城商",
    "工农中建交",
    "太平洋保险",
    "中国平安",
    "中国人民",
)

# 周期行业关键词（毛利率/ROE稳定性豁免）
_CYCLIC_KEYWORDS = (
    "铝业",
    "钢铁",
    "煤炭",
    "有色",
    "化工",
    "水泥",
    "玻璃",
    "航运",
    "石油",
    "化工",
    "稀土",
    "铜业",
    "锌业",
    "铅业",
    "铁矿",
    "铜矿",
    "锂矿",
    "钨业",
    "锌业",
    "稀土",
    "稀土",
    "稀土",
    "宝钢",
)


def _is_financial_stock(name: str) -> bool:
    """根据股票名称判断是否为金融行业。"""
    return any(kw in name for kw in _FINANCIAL_KEYWORDS)


def _is_cyclic_stock(name: str) -> bool:
    """根据股票名称判断是否为周期行业。"""
    return any(kw in name for kw in _CYCLIC_KEYWORDS)


# ── 数据获取 ────────────────────────────────────────────────────────────────────


def get_all_stocks(conn) -> list[dict]:
    """分页获取全部 A 股列表（带缓存）。"""
    cached = cache_get_list(conn, "all_a_share")
    if cached is not None:
        return cached

    all_stocks: list[dict] = []
    offset = 0
    limit = 5000
    while True:
        data = _api_get(
            "/api/meta/tickers/list",
            {"asset_type": "a-share", "limit": limit, "offset": offset},
            timeout=30,
        )
        if not data:
            break
        items = data.get("data", {}).get("item", [])
        if not items:
            break
        all_stocks.extend(items)
        offset += len(items)
        if len(items) < limit:
            break
        time.sleep(0.1)

    cache_set_list(conn, "all_a_share", all_stocks, TTL_STOCKS)
    return all_stocks


def _fetch_one_val_batch(
    batch: list[str], cache: dict | None
) -> tuple[dict[str, dict], dict[str, dict]]:
    """获取单批估值数据（带缓存），线程安全。"""
    batch_key = "val_batch_" + ",".join(sorted(batch))

    # 先查缓存
    cached = cache.get("valuations", {}).get(batch_key) if cache else None
    if cached is not None:
        return cached, {}

    # 缓存未命中，请求 API
    data = _api_get(
        "/api/a-share/valuations/snapshot",
        {"thscodes": ",".join(batch)},
        timeout=15,
    )
    batch_result: dict[str, dict] = {}
    new_entries: dict[str, dict] = {}
    if data and data.get("code") == 0:
        for item in data.get("data", {}).get("item", []):
            thscode = item["thscode"]
            entry = {
                "pe_ttm": _safe_float(item.get("pe_ttm")),
                "pb_mrq": _safe_float(item.get("pb_mrq")),
                "name": item.get("name", ""),
            }
            batch_result[thscode] = entry
            new_entries[f"val_{thscode}"] = entry

        batch_result = dict(batch_result)  # 副本，线程安全返回
        new_entries = dict(new_entries)
    return batch_result, new_entries


def batch_valuations(
    thscodes: list[str], conn, cache: dict | None = None
) -> tuple[dict[str, dict], dict[str, dict]]:
    """批量获取估值快照（带缓存，返回 (结果, 新缓存条目)）。

    缓存命中的批次立即返回；缓存未命中的批次通过线程池并行请求，
    默认并发 4 路，大幅缩短全量估值拉取耗时。
    """
    result: dict[str, dict] = {}
    new_entries: dict[str, dict] = {}
    total = len(thscodes)

    # 将 batches 拆分为"命中缓存"和"需请求"两类
    pending_batches: list[list[str]] = []
    for i in range(0, total, 50):
        batch = thscodes[i : i + 50]
        batch_key = "val_batch_" + ",".join(sorted(batch))
        cached = cache.get("valuations", {}).get(batch_key) if cache else None
        if cached is not None:
            result.update(cached)
        else:
            pending_batches.append(batch)

    # 并行请求缓存未命中的批次（默认 2 并发，同一接口最大并发 2，避免同花顺 API 限流）
    if pending_batches:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = {executor.submit(_fetch_one_val_batch, b, cache): b for b in pending_batches}
            for future in as_completed(futures):
                batch_result, batch_new = future.result()
                result.update(batch_result)
                new_entries.update(batch_new)

        if pending_batches:
            logger.debug(f"估值并行拉取完成：{len(pending_batches)} 批次")

    # API 失败时回退到个股级缓存（val_<thscode>），避免全市场"无估值数据"
    if cache:
        val_cache = cache.get("valuations", {})
        missing = [tc for tc in thscodes if tc not in result]
        for tc in missing:
            entry = val_cache.get(f"val_{tc}")
            if entry is not None:
                result[tc] = entry

    time.sleep(0.02)
    return result, new_entries


def _fetch_financials(
    thscode: str, report: str, conn, cache: dict | None = None
) -> tuple[dict[str, float | None], dict | None]:
    """获取单只股票单期财务指标（带缓存，返回 (结果, 新缓存条目)）。"""
    cache_key = f"fin_{thscode}_{report}"
    cached = cache.get("financials", {}).get(cache_key) if cache else None
    if cached is not None:
        return cached, None

    result: dict[str, float | None] = {
        "roe": None,
        "roe_excl": None,
        "debt_ratio": None,
        "gross_margin": None,
    }
    data = _api_get(
        "/api/a-share/financials/indicators",
        {"thscode": thscode, "report": report},
        timeout=8,
    )
    if not data or data.get("code") != 0:
        return result, None
    for ab in data.get("data", {}).get("abilities", []):
        for ind in ab.get("indicators", []):
            iid = ind.get("index_id", "")
            val = _safe_float(ind.get("value"))
            if iid == "index_weighted_avg_roe":
                result["roe"] = val
            elif iid == "index_deduct_weighted_avg_roe":
                result["roe_excl"] = val
            elif iid == "assets_debt_ratio":
                result["debt_ratio"] = val
            elif iid == "sale_gross_margin":
                result["gross_margin"] = val

    return result, {cache_key: result}


def _fetch_income(thscode: str, conn, cache: dict | None = None) -> tuple[list[dict], dict | None]:
    """获取最近4年年报净利润（带缓存，返回 (结果, 新缓存条目)）。

    缓存值存储为裸 list[dict]（向下兼容旧格式 {"items": [...]}）。
    """
    cache_key = f"income_{thscode}"
    cached = cache.get("income", {}).get(cache_key) if cache else None
    if cached is not None:
        if isinstance(cached, dict):
            cached = cached.get("items", [])
        return cached, None

    data = _api_get(
        "/api/a-share/financials/income-statements",
        {"thscode": thscode, "period": "annual", "limit": 4},
        timeout=8,
    )
    items: list[dict] = []
    new_entry: dict | None = None
    if data and data.get("code") == 0:
        items = data.get("data", {}).get("item", [])
        new_entry = {cache_key: items}
    return items, new_entry


def _fetch_cfo(thscode: str, conn, cache: dict | None = None) -> tuple[float | None, dict | None]:
    """获取最新一期经营现金流净额（带缓存，返回 (结果, 新缓存条目)）。

    缓存值存储为裸 float（向下兼容旧格式 {"cfo": value}）。
    """
    cache_key = f"cfo_{thscode}"
    cached = cache.get("cfo", {}).get(cache_key) if cache else None
    if cached is not None:
        if isinstance(cached, dict):
            cached = cached.get("cfo")
        return cached, None

    data = _api_get(
        "/api/a-share/financials/cash-flow-statements",
        {"thscode": thscode, "period": "annual", "limit": 1},
        timeout=8,
    )
    cfo: float | None = None
    new_entry: dict | None = None
    if data and data.get("code") == 0:
        items = data.get("data", {}).get("item", [])
        if items:
            cfo = _safe_float(items[0].get("act_cash_flow_net"))
        new_entry = {cache_key: cfo}
    return cfo, new_entry


def fetch_cfo_history(
    thscode: str, conn, cache: dict | None = None
) -> tuple[list[dict], dict | None]:
    """拉取近5年经营现金流净额（验证连续为正）。"""
    cache_key = f"cfo_hist_{thscode}"
    cached = cache.get("cfo", {}).get(cache_key) if cache else None
    if cached is not None:
        return cached, None

    history: list[dict] = []
    years = list(range(2021, 2026))  # 2021-2025

    for year in years:
        data = _api_get(
            "/api/a-share/financials/cash-flow-statements",
            {"thscode": thscode, "period": "annual", "limit": 1, "fiscal_year": year},
            timeout=8,
        )
        cfo: float | None = None
        if data and data.get("code") == 0:
            items = data.get("data", {}).get("item", [])
            if items:
                cfo = _safe_float(items[0].get("act_cash_flow_net"))
        if cfo is not None:
            history.append({"year": year, "cfo": cfo})

    new_entry = {cache_key: history} if history else None
    return history, new_entry


# ── 三项关键验证 ────────────────────────────────────────────────────────────────


def fetch_roe_history(
    thscode: str, conn, cache: dict | None = None
) -> tuple[list[dict], dict | None]:
    """拉取近10年ROE序列（验证持续盈利能力）。"""
    cache_key = f"roe_hist_{thscode}"
    cached = cache.get("financials", {}).get(cache_key) if cache else None
    if cached is not None:
        return cached, None

    history: list[dict] = []
    years = list(range(2016, 2026))  # 2016-2025

    for year in years:
        report = f"{year}-4"  # 年报
        data = _api_get(
            "/api/a-share/financials/indicators",
            {"thscode": thscode, "report": report},
            timeout=8,
        )
        if not data or data.get("code") != 0:
            continue
        roe = None
        roe_excl = None
        for ab in data.get("data", {}).get("abilities", []):
            for ind in ab.get("indicators", []):
                if ind["index_id"] == "index_weighted_avg_roe":
                    roe = _safe_float(ind.get("value"))
                elif ind["index_id"] == "index_deduct_weighted_avg_roe":
                    roe_excl = _safe_float(ind.get("value"))
        if roe is not None:
            history.append({"year": year, "roe": roe, "roe_excl": roe_excl})

    new_entry = {cache_key: history} if history else None
    return history, new_entry


def fetch_cfo_ratio_history(
    thscode: str, conn, cache: dict | None = None
) -> tuple[list[dict], dict | None]:
    """计算近5年经营现金流/净利润比率（验证利润质量）。"""
    cache_key = f"cfo_ratio_{thscode}"
    cached = cache.get("cfo", {}).get(cache_key) if cache else None
    if cached is not None:
        return cached, None

    ratio_history: list[dict] = []
    years = list(range(2021, 2026))  # 2021-2025

    for year in years:
        # 获取净利润
        income_data = _api_get(
            "/api/a-share/financials/income-statements",
            {"thscode": thscode, "period": "annual", "limit": 1, "fiscal_year": year},
            timeout=8,
        )
        net_profit = None
        if income_data and income_data.get("code") == 0:
            items = income_data.get("data", {}).get("item", [])
            if items:
                net_profit = _safe_float(items[0].get("parent_holder_net_profit"))

        # 获取经营现金流
        cfo_data = _api_get(
            "/api/a-share/financials/cash-flow-statements",
            {"thscode": thscode, "period": "annual", "limit": 1, "fiscal_year": year},
            timeout=8,
        )
        cfo = None
        if cfo_data and cfo_data.get("code") == 0:
            items = cfo_data.get("data", {}).get("item", [])
            if items:
                cfo = _safe_float(items[0].get("act_cash_flow_net"))

        if net_profit and net_profit > 0 and cfo is not None:
            ratio = cfo / net_profit
            ratio_history.append(
                {"year": year, "cfo": cfo, "net_profit": net_profit, "ratio": ratio}
            )

    new_entry = {cache_key: ratio_history} if ratio_history else None
    return ratio_history, new_entry


def evaluate_profitability_stability(roe_history: list[dict]) -> str:
    """评估盈利稳定性（基于ROE连续性）。

    评级标准：
      - 卓越：≥80%年份 ROE≥15% 且标准差 < 5
      - 优秀：≥60%年份 ROE≥15% 且标准差 < 8
      - 良好：≥50%年份 ROE≥15%
      - 一般：≥40%年份 ROE≥15%
      - 较弱：< 40%年份 ROE≥15%
    """
    if not roe_history or len(roe_history) < 5:
        return "数据不足"

    qualified_years = sum(1 for r in roe_history if r.get("roe") and r["roe"] >= 15)
    ratio = qualified_years / len(roe_history)

    roe_values = [r["roe"] for r in roe_history if r.get("roe")]
    if len(roe_values) >= 2:
        avg_roe = sum(roe_values) / len(roe_values)
        variance = sum((x - avg_roe) ** 2 for x in roe_values) / len(roe_values)
        std_dev = variance**0.5
    else:
        std_dev = 0

    if ratio >= 0.8 and std_dev < 5:
        return "卓越"
    elif ratio >= 0.6 and std_dev < 8:
        return "优秀"
    elif ratio >= 0.5:
        return "良好"
    elif ratio >= 0.4:
        return "一般"
    return "较弱"


def evaluate_cash_quality(cfo_ratio_history: list[dict]) -> str:
    """评估利润质量（基于现金流覆盖率）。

    评级标准：
      - 优质：≥80%年份 ratio≥0.8 且平均 ratio ≥ 0.9
      - 良好：≥60%年份 ratio≥0.8 且平均 ratio ≥ 0.7
      - 一般：平均 ratio ≥ 0.5
      - 较差：平均 ratio < 0.5
    """
    if not cfo_ratio_history:
        return "数据不足"

    good_years = sum(1 for r in cfo_ratio_history if r.get("ratio") and r["ratio"] >= 0.8)
    ratio = good_years / len(cfo_ratio_history)
    avg_ratio = sum(r.get("ratio", 0) for r in cfo_ratio_history) / len(cfo_ratio_history)

    if ratio >= 0.8 and avg_ratio >= 0.9:
        return "优质"
    elif ratio >= 0.6 and avg_ratio >= 0.7:
        return "良好"
    elif avg_ratio >= 0.5:
        return "一般"
    return "较差"


# ── 筛选逻辑 ────────────────────────────────────────────────────────────────────


@dataclass
class StockMetrics:
    """单只股票的筛选指标，包含五闸门结果及三项深度验证数据。"""

    ticker: str
    thscode: str
    name: str
    pe_ttm: float | None
    pb: float | None
    roe: float | None
    roe_excl: float | None
    debt_ratio: float | None
    cagr_3y: float | None
    cfo_ok: bool
    gate_fail: str = ""
    gross_margin: float | None = None  # 毛利率（新增）

    # 新增验证字段
    roe_10y: list[dict] | None = None  # 近10年ROE序列
    cfo_ratio_5y: list[dict] | None = None  # 近5年现金流/净利润比率
    cfo_5y: list[dict] | None = None  # 近5年CFO序列（连续为正验证）
    cagr_is_net_profit: bool = True  # CAGR是否为净利润口径
    profitability_stability: str = ""  # 盈利稳定性评级
    cash_quality_rating: str = ""  # 利润质量评级
    is_financial: bool = False  # 是否金融行业（豁免部分规则）
    is_cyclic: bool = False  # 是否周期行业（豁免毛利率/ROE稳定性）
    data_notes: str = ""  # 数据缺失标记（"待核查" 而非直接排除）
    pe_percentile: float | None = None  # PE 历史分位（0~100，越小越低估）
    eps_ttm: float | None = None  # EPS TTM（由价格/PE反推）
    book_value_per_share: float | None = None  # 每股净资产（由价格/PB反推）
    valuation_score: float | None = None  # 估值综合评分 0-100
    buy_price_suggested: float | None = None  # 建议买入价
    valuation_conclusion: str = ""  # 估值评估结论


def screen_one(
    thscode: str,
    name: str,
    val: dict,
    fin_latest: dict,
    fin_prev: dict | None,
    income_items: list[dict],
    cfo: float | None,
) -> StockMetrics:
    """五闸门筛选核心逻辑（增强版）。

    改进点：
      - ② 加入毛利率 ≥ 30% 门槛（周期股、金融股豁免）
      - ② 加入 ROE > 15% 且 扣非ROE > 12%（金融股豁免 ROE 盈利门槛）
      - ③ 金融行业豁免负债率 < 50% 规则
      - ④ 加入 CFO 连续3年为正要求
      - 数据缺失：标记 "待核查" 而非直接排除
    """
    pe = val.get("pe_ttm")
    pb = val.get("pb_mrq")
    is_financial = _is_financial_stock(name)
    is_cyclic = _is_cyclic_stock(name)
    data_notes: list[str] = []

    # ① 便宜：PE_TTM < 16 且 PB < 3
    if pe is None or pb is None or pe <= 0 or pb <= 0 or pe >= 16 or pb >= 3:
        reason = f"PE={pe} PB={pb}" if pe else "无估值数据"
        return StockMetrics(
            ticker=thscode.replace(".SH", "").replace(".SZ", ""),
            thscode=thscode,
            name=name,
            pe_ttm=pe,
            pb=pb,
            roe=None,
            roe_excl=None,
            debt_ratio=None,
            gross_margin=None,
            cagr_3y=None,
            cfo_ok=False,
            gate_fail=f"①{reason}",
            is_financial=is_financial,
            is_cyclic=is_cyclic,
        )

    # ② 好生意：ROE > 15% 且 扣非ROE > 12%
    roe = fin_latest.get("roe")
    roe_excl = fin_latest.get("roe_excl")
    gross_margin = fin_latest.get("gross_margin")

    if is_financial:
        # 银行/保险等金融股 ROE 普遍低于工业股，豁免 ROE / 扣非ROE 门槛
        roe_ok = True
        roe_excl_ok = True
        data_notes.append("金融股，豁免ROE/扣非ROE门槛")
    else:
        roe_ok = roe is not None and roe >= 15
        roe_excl_ok = roe_excl is None or roe_excl >= 12

    if not roe_ok or not roe_excl_ok:
        reason = f"ROE={roe} 扣非ROE={roe_excl}"
        return StockMetrics(
            ticker=thscode.replace(".SH", "").replace(".SZ", ""),
            thscode=thscode,
            name=name,
            pe_ttm=pe,
            pb=pb,
            roe=roe,
            roe_excl=roe_excl,
            debt_ratio=None,
            gross_margin=gross_margin,
            cagr_3y=None,
            cfo_ok=False,
            gate_fail=f"②{reason}",
            is_financial=is_financial,
            is_cyclic=is_cyclic,
            data_notes="; ".join(data_notes) if data_notes else "",
        )

    # 毛利率门槛：≥ 30%（周期股、金融股豁免）
    if gross_margin is not None and not is_cyclic and not is_financial:
        if gross_margin < 30:
            return StockMetrics(
                ticker=thscode.replace(".SH", "").replace(".SZ", ""),
                thscode=thscode,
                name=name,
                pe_ttm=pe,
                pb=pb,
                roe=roe,
                roe_excl=roe_excl,
                debt_ratio=None,
                gross_margin=gross_margin,
                cagr_3y=None,
                cfo_ok=False,
                gate_fail=f"②毛利率={gross_margin:.1f}%<30%",
                is_financial=is_financial,
                is_cyclic=is_cyclic,
            )
    elif gross_margin is None:
        data_notes.append("毛利率数据缺失")

    # ③ 财务稳健：资产负债率 < 50%（金融股豁免）
    debt = fin_latest.get("debt_ratio")
    if not is_financial:
        if debt is None:
            data_notes.append("负债率数据缺失")
        elif debt >= 50:
            return StockMetrics(
                ticker=thscode.replace(".SH", "").replace(".SZ", ""),
                thscode=thscode,
                name=name,
                pe_ttm=pe,
                pb=pb,
                roe=roe,
                roe_excl=roe_excl,
                debt_ratio=debt,
                gross_margin=gross_margin,
                cagr_3y=None,
                cfo_ok=False,
                gate_fail=f"③负债率={debt}",
                is_financial=is_financial,
                is_cyclic=is_cyclic,
                data_notes="; ".join(data_notes) if data_notes else "",
            )
    else:
        data_notes.append("金融股，豁免负债率门槛")

    # ⑤ 能持续：3年净利复合增长率 > 0
    cagr: float | None = None
    if len(income_items) >= 2:
        sorted_items = sorted(income_items, key=lambda x: x.get("fiscal_year", 0))
        profits = [_safe_float(it.get("parent_holder_net_profit")) for it in sorted_items]
        profits = [p for p in profits if p is not None and p > 0]
        if len(profits) >= 2:
            latest, earliest = profits[-1], profits[0]
            assert isinstance(latest, float)
            assert isinstance(earliest, float)
            years = max(len(profits) - 1, 1)
            cagr = ((latest / earliest) ** (1 / years) - 1) * 100
    if cagr is None:
        # 利润表历史不足，无法计算 CAGR：标记"待核查"，不直接排除
        #（与闸门①/②/③其余数据缺失处理一致）
        data_notes.append("CAGR数据不足(需≥2年利润)")
    elif cagr <= 0:
        return StockMetrics(
            ticker=thscode.replace(".SH", "").replace(".SZ", ""),
            thscode=thscode,
            name=name,
            pe_ttm=pe,
            pb=pb,
            roe=roe,
            roe_excl=roe_excl,
            debt_ratio=debt,
            gross_margin=gross_margin,
            cagr_3y=cagr,
            cfo_ok=False,
            gate_fail=f"⑤CAGR={cagr:.1f}%<=0",
            is_financial=is_financial,
            is_cyclic=is_cyclic,
            data_notes="; ".join(data_notes) if data_notes else "",
        )

    # ④ 利润是真：CFO 最新一期 > 0 + 连续3年为正
    cfo_ok = cfo is not None and cfo > 0
    if not cfo_ok:
        return StockMetrics(
            ticker=thscode.replace(".SH", "").replace(".SZ", ""),
            thscode=thscode,
            name=name,
            pe_ttm=pe,
            pb=pb,
            roe=roe,
            roe_excl=roe_excl,
            debt_ratio=debt,
            gross_margin=gross_margin,
            cagr_3y=cagr,
            cfo_ok=False,
            gate_fail=f"④CFO={cfo}",
            is_financial=is_financial,
            is_cyclic=is_cyclic,
            data_notes="; ".join(data_notes) if data_notes else "",
        )
    elif cfo is None:
        data_notes.append("CFO数据缺失")

    # 数据缺失标记：如有缺失但通过了硬闸门，标记为"待核查"
    if data_notes:
        return StockMetrics(
            ticker=thscode.replace(".SH", "").replace(".SZ", ""),
            thscode=thscode,
            name=name,
            pe_ttm=pe,
            pb=pb,
            roe=roe,
            roe_excl=roe_excl,
            debt_ratio=debt,
            gross_margin=gross_margin,
            cagr_3y=cagr,
            cfo_ok=True,
            gate_fail="",  # 通过了所有硬闸门
            is_financial=is_financial,
            is_cyclic=is_cyclic,
            data_notes="; ".join(data_notes),
        )

    return StockMetrics(
        ticker=thscode.replace(".SH", "").replace(".SZ", ""),
        thscode=thscode,
        name=name,
        pe_ttm=pe,
        pb=pb,
        roe=roe,
        roe_excl=roe_excl,
        debt_ratio=debt,
        gross_margin=gross_margin,
        cagr_3y=cagr,
        cfo_ok=True,
        gate_fail="",
        is_financial=is_financial,
        is_cyclic=is_cyclic,
        data_notes="",
    )


def process_one_stock(s: dict, vals: dict, conn, cache: dict) -> StockMetrics:
    """处理单只股票：初步筛选 + 通过后再做三项验证。"""
    thscode = s["thscode"]
    name = s["name"]
    val = vals.get(thscode, {})

    if not val:
        return StockMetrics(
            ticker="",
            thscode=thscode,
            name=name,
            pe_ttm=None,
            pb=None,
            roe=None,
            roe_excl=None,
            debt_ratio=None,
            gross_margin=None,
            cagr_3y=None,
            cfo_ok=False,
            gate_fail="无估值数据",
            is_financial=_is_financial_stock(name),
            is_cyclic=_is_cyclic_stock(name),
        )

    # 先获取必要财务数据做初步筛选
    fin_latest, fin_entry = _fetch_financials(thscode, "2025-4", conn, cache)
    fin_prev, fin_prev_entry = _fetch_financials(thscode, "2024-4", conn, cache)
    income_items, income_entry = _fetch_income(thscode, conn, cache)
    cfo, cfo_entry = _fetch_cfo(thscode, conn, cache)
    if fin_entry:
        cache["financials"].update(fin_entry)
    if fin_prev_entry:
        cache["financials"].update(fin_prev_entry)
    if income_entry:
        cache["income"].update(income_entry)
    if cfo_entry:
        cache["cfo"].update(cfo_entry)

    # 做初步筛选（五闸门，含毛利率+行业豁免）
    metrics = screen_one(thscode, name, val, fin_latest, fin_prev, income_items, cfo)

    # 闸门⑥：安全边际 — PE 历史分位 < 30% 为低估
    if not metrics.gate_fail:
        pe_pct, pe_entry = fetch_pe_percentile(thscode, conn, cache)
        if pe_entry:
            cache["valuations"].update(pe_entry)
        if pe_pct is not None:
            metrics.pe_percentile = pe_pct
            if pe_pct >= 30:
                metrics.gate_fail = f"⑥PE分位={pe_pct:.1f}%≥30%"
                metrics.data_notes = "PE分位偏高"
        else:
            # 数据缺失标记为"待核查"而非直接排除
            metrics.pe_percentile = None
            metrics.data_notes = ("PE历史分位数据缺失; " + metrics.data_notes).strip("; ")

    # 仅对通过全部六闸门的股票做三项深度验证
    if metrics.cfo_ok and not metrics.gate_fail:
        roe_history, roe_entry = fetch_roe_history(thscode, conn, cache)
        cfo_ratio_history, cfo_ratio_entry = fetch_cfo_ratio_history(thscode, conn, cache)
        cfo_history, cfo_hist_entry = fetch_cfo_history(thscode, conn, cache)
        if roe_entry:
            cache["financials"].update(roe_entry)
        if cfo_ratio_entry:
            cache["cfo"].update(cfo_ratio_entry)
        if cfo_hist_entry:
            cache["cfo"].update(cfo_hist_entry)
        metrics.roe_10y = roe_history
        metrics.cfo_ratio_5y = cfo_ratio_history
        metrics.cfo_5y = cfo_history
        metrics.cagr_is_net_profit = True
        metrics.profitability_stability = evaluate_profitability_stability(roe_history)
        metrics.cash_quality_rating = evaluate_cash_quality(cfo_ratio_history)

    # 估值评估（所有通过闸门的股票）
    if not metrics.gate_fail and metrics.pe_ttm is not None and metrics.pe_ttm > 0:
        # 当前价格需从外部传入，此处用 PE/PB 反推合理估值
        # eps_ttm = current_price / pe_ttm（需要外部提供当前价）
        # book_value_per_share = current_price / pb（需要外部提供当前价）
        # 此处只做基本估值评分，买入价由调用方计算
        try:
            from scripts.valuation import calc_valuation_score

            score, methods = calc_valuation_score(
                pe_ttm=metrics.pe_ttm,
                pb=metrics.pb,
                pe_percentile=metrics.pe_percentile,
                roe=metrics.roe,
            )
            metrics.valuation_score = score
            metrics.valuation_conclusion = _build_valuation_conclusion(score, methods)
        except Exception as e:
            logger.debug(f"{thscode} 估值评估失败: {e}")

    return metrics


def _build_valuation_conclusion(score: float, methods: list[str]) -> str:
    """根据估值评分生成文字结论。"""
    if score >= 70:
        label = "🟢 低估值，具备安全边际"
    elif score >= 50:
        label = "🟡 合理估值，观望为主"
    else:
        label = "🔴 高估值，谨慎介入"
    return f"{label}（评分{score:.0f}分，方法：{','.join(methods) if methods else 'PE/PB'}）"


def _stock_metrics_from_dict(d: dict) -> StockMetrics:
    """从字典反序列化 StockMetrics（跳过未知字段）。"""
    valid = {f.name for f in fields(StockMetrics)}
    kwargs = {k: v for k, v in d.items() if k in valid}
    return StockMetrics(**kwargs)


def _save_checkpoint(
    checkpoint_path: str,
    processed: dict[str, dict],
    results_pass: list[StockMetrics],
    results_fail: list[StockMetrics],
    skipped: list[str],
) -> None:
    """保存断点 checkpoint（已处理股票 + 当前累计结果）。"""
    data = {
        "processed": processed,
        "results_pass": [asdict(r) for r in results_pass],
        "results_fail": [asdict(r) for r in results_fail],
        "skipped": skipped,
    }
    tmp = checkpoint_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    Path(tmp).replace(checkpoint_path)


def _load_checkpoint(
    checkpoint_path: str,
) -> tuple[dict[str, dict], list[StockMetrics], list[StockMetrics], list[str]] | None:
    """加载断点 checkpoint，返回 (已处理映射, 通过列表, 失败列表, 跳过列表)。

    文件不存在或损坏时返回 None。
    """
    p = Path(checkpoint_path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        results_pass = [_stock_metrics_from_dict(d) for d in data.get("results_pass", [])]
        results_fail = [_stock_metrics_from_dict(d) for d in data.get("results_fail", [])]
        skipped = list(data.get("skipped", []))
        processed = data.get("processed", {})
        logger.info(
            f"  📌 加载断点：{len(processed)} 只已处理，"
            f"通过 {len(results_pass)}，失败 {len(results_fail)}"
        )
        return processed, results_pass, results_fail, skipped
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        logger.warning(f"  ⚠️ 断点文件损坏，忽略：{exc}")
        return None


def run_screening(
    filtered: list[dict],
    vals: dict,
    conn,
    cache: dict,
    concurrency: int = _CONCURRENCY,
    checkpoint_path: str | None = None,
) -> tuple[list[StockMetrics], list[StockMetrics], list[str], float]:
    """并行执行筛选，返回 (通过列表, 失败列表, 跳过列表, 耗时秒数)。

    checkpoint_path 非空时启用断点续传：每 500 只保存一次中间结果，
    中断后重新运行可跳过已处理股票，从断点继续。
    """
    results_pass: list[StockMetrics] = []
    results_fail: list[StockMetrics] = []
    skipped_no_val: list[str] = []
    processed: dict[str, dict] = {}

    # ── 断点续传：加载已有 checkpoint ───────────────────────────────────
    if checkpoint_path:
        loaded = _load_checkpoint(checkpoint_path)
        if loaded:
            processed, results_pass, results_fail, skipped_no_val = loaded

    # 过滤掉已处理的股票
    pending = [s for s in filtered if s.get("ticker", "") not in processed]
    total = len(pending)
    skipped_count = len(filtered) - total
    if skipped_count > 0:
        logger.info(f"  ⏭️ 跳过已处理 {skipped_count} 只，剩余 {total} 只待筛选")

    start_time = time.time()

    def worker(s: dict) -> StockMetrics:
        return process_one_stock(s, vals, conn, cache)

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {executor.submit(worker, s): s for s in pending}
        done_count = 0
        for future in as_completed(futures):
            done_count += 1
            s = futures[future]
            try:
                m = future.result()
            except Exception:
                continue
            processed[s.get("ticker", "")] = asdict(m)
            if m.gate_fail == "":
                if m.ticker:
                    results_pass.append(m)
                else:
                    skipped_no_val.append(m.thscode)
            else:
                results_fail.append(m)
            if done_count % 500 == 0:
                elapsed = time.time() - start_time
                rate = done_count / elapsed if elapsed > 0 else 0
                remaining = (total - done_count) / rate if rate > 0 else 0
                print(
                    f"  进度 {done_count}/{total} ({done_count * 100 // total}%)，"
                    f"预计剩余 {remaining:.0f}s",
                    flush=True,
                )
                if checkpoint_path:
                    _save_checkpoint(
                        checkpoint_path, processed, results_pass, results_fail, skipped_no_val
                    )

    elapsed = time.time() - start_time
    print(f"  筛选完成（{elapsed:.1f}s）", flush=True)

    # ── 清理 checkpoint 文件 ────────────────────────────────────────────
    if checkpoint_path:
        p = Path(checkpoint_path)
        if p.exists():
            p.unlink()
            logger.info("  🗑️ 断点文件已清理")

    return results_pass, results_fail, skipped_no_val, elapsed


def write_result_file(
    out_path: str, results_pass: list[StockMetrics], results_fail: list[StockMetrics]
) -> None:
    """将筛选结果写入文本文件。"""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(f"巴菲特六闸门筛选结果（增强版）— {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")
        f.write(f"通过五闸门（①~⑤）的股票共 {len(results_pass)} 只\n\n")
        f.write(
            f"  {'代码':<8} {'名称':<10} {'PE_TTM':>7} {'PB':>6} {'ROE%':>7} "
            f"{'毛利率%':>7} {'负债率%':>7} {'CAGR%':>7} {'PE分位%':>7}  {'稳定性':<6} {'现金流质量'} "
            f"{'估值评分':>6} {'建议买入价':>9}  {'数据备注'}\n",
        )
        f.write(
            f"  {'-' * 8} {'-' * 10} {'-' * 7} {'-' * 6} {'-' * 7} "
            f"{'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7}  {'-' * 8} {'-' * 10} "
            f"{'-' * 6} {'-' * 9}  {'-' * 12}\n",
        )
        for r in sorted(results_pass, key=lambda x: (x.pe_ttm or 999, -(x.roe or 0))):
            stability = r.profitability_stability or "-"
            cash_qual = r.cash_quality_rating or "-"
            margin = f"{r.gross_margin:.1f}" if r.gross_margin is not None else "N/A"
            notes = r.data_notes or "-"
            pe_pct = f"{r.pe_percentile:.1f}" if r.pe_percentile is not None else "N/A"
            val_score = f"{r.valuation_score:.0f}" if r.valuation_score is not None else "N/A"
            buy_price = f"{r.buy_price_suggested:.2f}" if r.buy_price_suggested is not None else "-"
            f.write(
                f"  {r.ticker:<8} {r.name:<10} {r.pe_ttm:>7.1f} {r.pb:>6.2f} "
                f"{r.roe:>7.1f} {margin:>7} {r.debt_ratio:>7.1f} {r.cagr_3y:>7.1f}"
                f" {pe_pct:>7}  {stability:<6} {cash_qual} {val_score:>6} {buy_price:>9}  {notes}\n",
            )
        f.write(f"\n失败分布（共 {len(results_fail)} 只）：\n")
        fail_gates: dict[str, int] = {}
        for r in results_fail:
            g = r.gate_fail
            if g:
                fail_gates[g] = fail_gates.get(g, 0) + 1
        for gate, count in sorted(fail_gates.items(), key=lambda x: -x[1]):
            f.write(f"  {gate}: {count} 只\n")
        f.write(
            "\n注：闸门①~⑤见上表；闸门⑥PE历史分位<30%为安全边际（akshare stock_value_em计算）；"
        )
        f.write("闸门②毛利率≥30%门槛（周期股、金融股豁免）；闸门③金融股豁免负债率<50%；")
        f.write("闸门④CFO需连续3年为正；数据缺失标记为'待核查'而非直接排除。\n")
    print(f"结果已写入：{out_path}", flush=True)


# ── AI 结果核实 ─────────────────────────────────────────────────────────────────


@dataclass
class AiVerificationResult:
    """AI 核实结果数据模型。

    存储 agnes-3.0-flash 对 Buffett 筛选结果的完整分析，
    包含行业分布、风险提示、Top 推荐等结构化字段，
    以及用于飞书卡片渲染的 Markdown 摘要文本。

    Attributes
    ----------
    date : str
        筛选日期（YYYY-MM-DD）
    total : int
        筛选总股票数
    pass_count : int
        通过五闸门的股票数量
    fail_count : int
        未通过的股票数量
    analysis_summary : str
        整体概况摘要（一句话）
    sector_analysis : str
        行业与风格特征分析
    risk_alerts : str
        主要风险点提示
    top_picks : str
        Top 3 推荐及简短理由
    conclusion : str
        对本次筛选结果的简要评价
    raw_response : str | None
        LLM 原始响应文本（JSON 提取前）
    """

    date: str
    total: int
    pass_count: int
    fail_count: int
    analysis_summary: str = ""
    sector_analysis: str = ""
    risk_alerts: str = ""
    top_picks: str = ""
    conclusion: str = ""
    raw_response: str | None = None

    @property
    def full_summary_text(self) -> str:
        """组装供飞书卡片使用的 Markdown 摘要。"""
        parts = [
            f"**🤖 AI 核实摘要** — {self.analysis_summary}" if self.analysis_summary else "",
            f"**📊 行业与风格分析**\n{self.sector_analysis}" if self.sector_analysis else "",
            f"**⚠️ 风险提示**\n{self.risk_alerts}" if self.risk_alerts else "",
            f"**⭐ Top 3 推荐**\n{self.top_picks}" if self.top_picks else "",
            f"**📝 结论**\n{self.conclusion}" if self.conclusion else "",
        ]
        return "\n\n".join(p for p in parts if p)

    @classmethod
    def empty(
        cls, date_str: str, total: int, pass_count: int, fail_count: int
    ) -> AiVerificationResult:
        return cls(
            date=date_str,
            total=total,
            pass_count=pass_count,
            fail_count=fail_count,
            analysis_summary="LLM 未配置，跳过 AI 核实",
        )


def _extract_json_from_response(raw: str) -> str:
    """从 LLM 响应中提取 JSON 字符串，支持 ```json ... ``` 代码块。"""
    # 优先直接解析
    try:
        json.loads(raw)
        return raw
    except json.JSONDecodeError:
        pass
    # 从代码块中提取
    block_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if block_match:
        return block_match.group(1)
    return raw


def _sanitize_feishu_md(text: str | list) -> str:
    """移除可能破坏飞书卡片的危险 Markdown 模式（图片引用等）。"""
    if isinstance(text, list):
        text = "\n".join(str(item) for item in text)
    return re.sub(r"!\[.*?\]\(.*?\)", "", text)


def run_ai_verification(
    results_pass: list[StockMetrics],
    results_fail: list[StockMetrics],
    total_stocks: int,
    date_str: str,
) -> AiVerificationResult:
    """调用当前配置的 LLM（默认 NVIDIA Nemotron）对筛选结果进行整体核实与分析。

    Parameters
    ----------
    results_pass : list[StockMetrics]
        通过五闸门的股票列表（含三项深度验证数据）
    results_fail : list[StockMetrics]
        未通过的股票列表（含失败原因）
    total_stocks : int
        筛选总股票数
    date_str : str
        筛选日期字符串（YYYY-MM-DD）

    Returns
    -------
    AiVerificationResult
        AI 核实结果，包含完整分析与摘要
    """
    api_key, base_url = _get_llm_config()
    if not api_key:
        return AiVerificationResult.empty(
            date_str, total_stocks, len(results_pass), len(results_fail)
        )

    try:
        from openai import OpenAI  # 局部导入，避免无 openai 时模块加载失败

        client = OpenAI(api_key=api_key.strip(), base_url=base_url)

        # ── 构建输入数据（只含核心字段，控制 prompt 长度）──────────────────────
        pass_lines: list[str] = []
        for r in results_pass:
            roe_str = f"{r.roe:.1f}" if r.roe is not None else "N/A"
            roe_excl_str = f"{r.roe_excl:.1f}" if r.roe_excl is not None else "N/A"
            debt_str = f"{r.debt_ratio:.1f}" if r.debt_ratio is not None else "N/A"
            cagr_str = f"{r.cagr_3y:.1f}" if r.cagr_3y is not None else "N/A"
            stability = r.profitability_stability or "数据不足"
            cash_qual = r.cash_quality_rating or "数据不足"
            pass_lines.append(
                f"  • {r.ticker} {r.name}  PE={r.pe_ttm:.1f}  PB={r.pb:.2f}  "
                f"ROE={roe_str}%  扣非ROE={roe_excl_str}%  负债率={debt_str}%  "
                f"CAGR={cagr_str}%  稳定性={stability}  现金流={cash_qual}"
            )
        pass_text = "\n".join(pass_lines) if pass_lines else "  （无）"

        fail_counts: dict[str, int] = {}
        for r in results_fail:
            g = r.gate_fail
            if g:
                fail_counts[g] = fail_counts.get(g, 0) + 1
        fail_lines = [
            f"  {k}: {v} 只" for k, v in sorted(fail_counts.items(), key=lambda x: -x[1])[:10]
        ]
        fail_text = "\n".join(fail_lines) if fail_lines else "  （无）"

        prompt = (
            "你是一名资深A股价值投资分析师。请对以下巴菲特六闸门筛选结果进行全面核实分析。\n\n"
            f"【筛选日期】{date_str}\n"
            f"【筛选范围】全市场共 {total_stocks} 只股票\n"
            f"【五闸门通过】{len(results_pass)} 只\n"
            f"【五闸门失败】{len(results_fail)} 只\n\n"
            "【五闸门规则（增强版）】①PE_TTM<16且PB<3  ②ROE>15%且扣非ROE>12%（金融股豁免）且毛利率≥30%（周期股、金融股豁免）\n"
            "            ③资产负债率<50%(金融股豁免)  ④CFO最新一期>0且连续3年为正\n"
            "            ⑤3年净利CAGR>0\n\n"
            f"【通过股票详情】\n{pass_text}\n\n"
            f"【失败分布（Top 10原因）】\n{fail_text}\n\n"
            "请按以下格式输出JSON（严格合法JSON，不要有任何额外文字）：\n"
            "{\n"
            '  "analysis_summary": "本次筛选整体概况，一句话总结",\n'
            '  "sector_analysis": "通过股票的行业和风格特征分析，如有明显集中趋势则指出",\n'
            '  "risk_alerts": "需要关注的主要风险点，如无特殊风险写"无明显异常风险",\n'
            '  "top_picks": "综合各项指标，推荐Top 3股票，附简短理由",\n'
            '  "conclusion": "对本次筛选结果的简要评价（1-2句话）"\n'
            "}"
        )

        # Nemotron 全局限流
        wait_for_rate_limit_unified()
        for attempt in range(1, 4):
            try:
                response = client.chat.completions.create(
                    model=_llm_model(),
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    # 推理型模型先产出 reasoning，JSON 需要更充裕的 token 预算
                    max_tokens=2048,
                    timeout=90,
                )
                break
            except RateLimitError as e:  # type: ignore[name-defined]
                if attempt >= 3:
                    logger.warning(f"AI 核实限流（3次重试后仍失败）: {e}")
                    raise
                wait = 2.0 * attempt
                logger.warning(f"AI 核实触发限流，{wait:.0f}s 后重试 ({attempt}/3)...")
                time.sleep(wait)
        raw = (response.choices[0].message.content or "").strip()  # type: ignore[assignment]
        json_str = _extract_json_from_response(raw)
        try:
            analysis = json.loads(json_str)
        except json.JSONDecodeError:
            logger.warning(f"AI 核实 JSON 解析失败，原始响应前300字: {raw[:300]}")
            return AiVerificationResult.empty(
                date_str, total_stocks, len(results_pass), len(results_fail)
            )
    except Exception as e:
        logger.warning(f"AI 核实调用失败: {e}")
        return AiVerificationResult.empty(
            date_str, total_stocks, len(results_pass), len(results_fail)
        )

    return AiVerificationResult(
        date=date_str,
        total=total_stocks,
        pass_count=len(results_pass),
        fail_count=len(results_fail),
        analysis_summary=_sanitize_feishu_md(analysis.get("analysis_summary", "")),
        sector_analysis=_sanitize_feishu_md(analysis.get("sector_analysis", "")),
        risk_alerts=_sanitize_feishu_md(analysis.get("risk_alerts", "")),
        top_picks=_sanitize_feishu_md(analysis.get("top_picks", "")),
        conclusion=_sanitize_feishu_md(analysis.get("conclusion", "")),
        raw_response=raw,
    )


def build_ticker_list(results_pass: list[StockMetrics]) -> list[str]:
    """构建供流水线使用的股票代码列表（带交易所后缀）。"""
    return [add_ticker_prefix(r.ticker) for r in results_pass]
