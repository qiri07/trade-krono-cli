#!/usr/bin/env python3
"""combined_stock_analysis 选股线代码收集模块。

包含从各选股线结果文件中提取 6 位代码集合的函数，
以及 collect_source_sets 汇总函数。
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from loguru import logger

from scripts._utils import is_bse_code, normalize_ticker_key


def _date_tags(date_str: str) -> tuple[str, str]:
    """返回 (无连字符, 有连字符) 两种日期格式。"""
    return date_str.replace("-", ""), date_str


# 各选股线结果文件名模板（date_compact 无连字符，date_dash 有连字符）
_TEMPLATES: dict[str, str] = {
    "buffett": "buffett_screen_{dc}.txt",
    "buffett_wl": "buffett_dynamic_whitelist.txt",
    "resonance": "macd_resonance_{dd}.json",
    "multi_head": "multi_head_{dc}.txt",
    "double_ma": "double_ma_golden_cross_{dd}.json",
    "macd_ma": "macd_ma_screener_{dc}.json",
    "six_dim": "six_dim_screen_{dc}.json",
    "launch_signal": "launch_signal_{dc}.json",
    "fivemust": "fivemust_screen_{dc}.csv",
    "strict": "strict_screen_{dc}.txt",
}

# czsc 缠论信号结果文件名（在 outputs/czsc_signal_scan/，不在 _RESULTS）
_CZSC_TEMPLATES: dict[str, str] = {
    "czsc_bi_ma": "matched_bi_ma_{dc}.csv",
    "czsc_third_buy": "matched_third_buy_{dc}.csv",
}

# 选股线中文名（用于展示）
_SOURCE_LABELS: dict[str, str] = {
    "whitelist": "白名单/巴菲特",
    "resonance": "三线共振",
    "multi_head": "多头排列",
    "double_ma": "双均线金叉",
    "macd_ma": "MACD+均线",
    "czsc_bi_ma": "缠论-笔向上+均线多头",
    "czsc_third_buy": "缠论-三买+笔向上",
    "intraday": "盘中共振",
    "six_dim": "六维选股",
    "launch_signal": "大行情启动信号",
    "fivemust": "五必筛选",
    "strict": "严格筛选",
}


def _valid_code6(code6: str) -> bool:
    """6 位数字且非北交所代码视为有效证券代码。"""
    return len(code6) == 6 and code6.isdigit() and not is_bse_code(code6)


def _codes_from_json_array(
    path: Path,
    *,
    field: str = "ticker",
    items_key: str | None = None,
    predicate: Callable[[dict[str, object]], bool] | None = None,
) -> set[str]:
    """从 JSON 文件提取指定字段的 6 位代码集合。

    默认将顶层 JSON 数组逐项取 item[field]；设置 items_key 时，从
    data[items_key] 取数组。每项经 normalize_ticker_key 归一化后取末段
    6 位数字，排除北交所。字段缺失或非法项跳过；设置 predicate 时，
    仅对 predicate(item) 为真的条目提取代码。
    """
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    if items_key and isinstance(data, dict):
        items = data.get(items_key, [])
    elif isinstance(data, list):
        items = data
    else:
        items = []
    codes: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        if predicate is not None and not predicate(item):
            continue
        ticker = item.get(field, "")
        if not ticker:
            continue
        code6 = normalize_ticker_key(ticker).split(".")[-1]
        if _valid_code6(code6):
            codes.add(code6)
    return codes

# 结果目录（collect_source_sets 的默认根；可用同名参数覆盖以支持测试隔离）
# 默认通过 get_settings() 获取，见 collect_source_sets 中的 None 处理


def _codes_from_buffett_screen(path: Path) -> set[str]:
    """从巴菲特筛选 txt 提取通过股票的 6 位代码集合（排除北交所）。"""
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    codes: set[str] = set()
    in_table = False
    for line in text.splitlines():
        if "代码" in line and "名称" in line:
            in_table = True
            continue
        if not in_table:
            continue
        stripped = line.strip()
        if not stripped or "--------" in stripped:
            continue
        if "失败分布" in stripped:
            break
        m = re.match(r"^\s*(\d{6}(?:\.\w+)?)\s+(\S+)", stripped)
        if not m:
            continue
        raw = m.group(1)
        code6 = raw.split(".")[0]
        # 排除北交所（920 开头或 .BJ 后缀）
        if is_bse_code(code6) or raw.upper().endswith(".BJ"):
            continue
        codes.add(code6)
    return codes


def _codes_from_buffett_whitelist(path: Path) -> set[str]:
    """从动态白名单文件读取 6 位代码集合（排除北交所）。"""
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8").strip()
    codes: set[str] = set()
    for c in text.split(","):
        c = c.strip()
        if not c:
            continue
        code6 = c.split(".")[0]
        if is_bse_code(code6) or c.upper().endswith(".BJ"):
            continue
        codes.add(code6)
    return codes


def _codes_from_buffett_analysis_dirs(results_dir: Path, date_str: str) -> set[str]:
    """从当日的 ``outputs/results/<code>/`` 分析目录提取 6 位代码集合。

    目录本身可能来自更早日期（如 2026-10-14 的批量分析），不能无条件计入当日白名单；
    仅当目录内存在当日证据（``full_states_log_<date>*.json``，或 ``complete_report.md``
    的 mtime 落在该日期）时才收录。

    Args:
        results_dir: 结果根目录 ``outputs/results``。
        date_str: 目标日期 ``YYYY-MM-DD``。

    Returns:
        6 位代码集合（已排除北交所/港股）。
    """
    if not results_dir.exists():
        return set()
    codes: set[str] = set()
    for d in results_dir.iterdir():
        if not (d.is_dir() and re.fullmatch(r"\d{6}", d.name)):
            continue
        has_evidence = any(d.glob(f"full_states_log_{date_str}*.json"))
        if not has_evidence:
            report = d / "complete_report.md"
            if report.exists():
                try:
                    has_evidence = datetime.fromtimestamp(report.stat().st_mtime).strftime(
                        "%Y-%m-%d"
                    ) == date_str
                except OSError:
                    has_evidence = False
        if not has_evidence:
            continue
        if is_bse_code(d.name):
            continue
        codes.add(d.name)
    return codes


def _codes_from_resonance(path: Path) -> set[str]:
    """从三线共振 JSON 提取 ticker 集合。"""
    return _codes_from_json_array(path)


def _codes_from_multi_head(path: Path) -> set[str]:
    """从多头排列 txt 提取全部带前缀 ticker 的 6 位代码（排除北交所/港股）。"""
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    found = set(re.findall(r"\b(?:sh|sz|bj|hk)\.(\d{6})", text))
    return {code for code in found if _valid_code6(code)}


def _codes_from_double_ma(path: Path) -> set[str]:
    """从双均线金叉 JSON 提取 ticker 集合。"""
    return _codes_from_json_array(path)


def _codes_from_macd_ma(path: Path) -> set[str]:
    """从 MACD+均线筛选 JSON 提取 ticker 集合（格式与双均线一致）。"""
    return _codes_from_double_ma(path)


def _codes_from_six_dim(path: Path) -> set[str]:
    """从六维选股 JSON 提取 ticker 集合。

    JSON 结构：{"results": [{"code": "600519", ...}, ...]}，code 为 6 位裸代码。
    """
    return _codes_from_json_array(path, field="code", items_key="results")


def _codes_from_launch_signal(path: Path) -> set[str]:
    """从启动信号 JSON 提取触发信号的 6 位代码集合。

    JSON 结构：{"signals": [{"code": "600519", "signal": true, ...}, ...]}，
    仅提取 signal=True 的条目，code 为 6 位裸代码。
    """
    return _codes_from_json_array(
        path,
        field="code",
        items_key="signals",
        predicate=lambda item: item.get("signal") is True,
    )


def _codes_from_fivemust(path: Path) -> set[str]:
    """从五必筛选 CSV 提取 code 列的 6 位代码集合。

    CSV 列包含 code（6 位裸代码）、name、close 等，由
    scripts.a_stock_screen.cli._run_fivemust 输出。
    """
    if not path.exists():
        return set()
    codes: set[str] = set()
    try:
        with open(path, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                raw = (row.get("code") or "").strip()
                code6 = raw.split(".")[-1] if "." in raw else raw
                if len(code6) != 6 or not code6.isdigit():
                    continue
                if is_bse_code(code6):
                    continue
                # 只读取 passed=True 的股票，避免汇集线命中数虚高
                if str(row.get("passed") or "").strip().lower() != "true":
                    continue
                codes.add(code6)
    except (OSError, csv.Error):
        return set()
    return codes


def _codes_from_strict_screen(path: Path) -> set[str]:
    """从严格筛选 txt 提取通过股票的 6 位代码集合。

    每行格式：  600519 | PE=15.23 | 负债率=45.6 | 股息率=3.5% | CFO_3y>0=True
    提取行首的 6 位数字作为代码。
    """
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    found = set(re.findall(r"^\s*(\d{6})\s*\|", text, re.MULTILINE))
    return {code for code in found if _valid_code6(code)}


def _codes_from_czsc_csv(path: Path) -> set[str]:
    """从 czsc 信号扫描 CSV 提取 6 位代码集合。

    CSV 列：symbol, dt, close, signals, matched_signals
    symbol 为带前缀 ticker，如 sh.600519，取其末段 6 位代码。

    Args:
        path: czsc 扫描输出的 CSV 路径。

    Returns:
        6 位代码集合；文件缺失或格式异常时返回空集。
    """
    if not path.exists():
        return set()
    codes: set[str] = set()
    try:
        with open(path, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                symbol = (row.get("symbol") or "").strip()
                if not symbol:
                    continue
                code6 = symbol.split(".")[-1].strip()
                if len(code6) != 6 or not code6.isdigit():
                    continue
                # 排除北交所（920 开头）
                if is_bse_code(code6):
                    continue
                codes.add(code6)
    except (OSError, csv.Error):
        return set()
    return codes


def _warn_missing_source(
    label: str,
    path_display: str,
    date_str: str,
    step_hint: str,
    prefix: str = "选股线",
) -> None:
    """防御性告警：来源文件缺失会让该线静默记 0 只。"""
    logger.warning(
        f"⚠️ {prefix} [{label}] 结果文件缺失：{path_display}（{date_str}），该线记 0 只；"
        f"如非预期请检查 daily_flow.sh 是否已先跑 {step_hint} 步骤"
    )


def collect_source_sets(
    date_str: str,
    results_dir: Path | None = None,
    czsc_dir: Path | None = None,
) -> dict[str, set[str]]:
    """汇总各选股线的 6 位代码集合。

    返回 {来源键: 6 位代码集合}。

    来源键说明：
      - whitelist: 白名单/巴菲特（三路并集后仅计 1 个来源，避免交集计数虚高）
        · 巴菲特动态白名单 buffett_dynamic_whitelist.txt
        · 当日巴菲特筛选结果 buffett_screen_{dc}.txt
        · 当日 daily_analysis 分析目录 outputs/results/<code>/
      - resonance: 三线共振（MACD DIF）macd_resonance_{dd}.json
      - multi_head: 多头排列 multi_head_{dc}.txt
      - double_ma: 双均线金叉 double_ma_golden_cross_{dd}.json
      - macd_ma: MACD+均线筛选 macd_ma_screener_{dc}.json（第10步，MA5>MA13+MACD>0
        +剔ST/小市值/PE异常，保留涨停股）
      - czsc_bi_ma: 缠论-笔向上+均线多头
      - czsc_third_buy: 缠论-三买+笔向上
      - intraday: 盘中共振（从最新的 intraday_scan_YYYYMMDD_HHMM.json 读取）

    注意：白名单/巴菲特被合并为单一 "whitelist" 来源参与命中计数；
    其余选股线独立计数。
    """
    if results_dir is None:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        results_dir = Path(get_settings().results_dir)
    if czsc_dir is None:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        czsc_dir = Path(get_settings().cache_dir).parent / "czsc_signal_scan"

    dc, dd = _date_tags(date_str)
    fmaps = {k: t.format(dc=dc, dd=dd) for k, t in _TEMPLATES.items()}

    result: dict[str, set[str]] = {}

    # 白名单三路并集：动态白名单 + 当日筛选 + 当日分析目录
    whitelist_codes = _codes_from_buffett_whitelist(results_dir / fmaps["buffett_wl"])
    whitelist_codes |= _codes_from_buffett_screen(results_dir / fmaps["buffett"])
    whitelist_codes |= _codes_from_buffett_analysis_dirs(results_dir, date_str)
    result["whitelist"] = whitelist_codes

    result["resonance"] = _codes_from_resonance(results_dir / fmaps["resonance"])
    result["multi_head"] = _codes_from_multi_head(results_dir / fmaps["multi_head"])
    result["double_ma"] = _codes_from_double_ma(results_dir / fmaps["double_ma"])
    result["macd_ma"] = _codes_from_macd_ma(results_dir / fmaps["macd_ma"])
    result["six_dim"] = _codes_from_six_dim(results_dir / fmaps["six_dim"])
    result["launch_signal"] = _codes_from_launch_signal(
        results_dir / fmaps["launch_signal"]
    )
    result["fivemust"] = _codes_from_fivemust(results_dir / fmaps["fivemust"])
    result["strict"] = _codes_from_strict_screen(results_dir / fmaps["strict"])

    # czsc 缠论信号（两个预设，独立于其他选股线计数）
    dc, _ = _date_tags(date_str)
    result["czsc_bi_ma"] = _codes_from_czsc_csv(
        czsc_dir / _CZSC_TEMPLATES["czsc_bi_ma"].format(dc=dc)
    )
    result["czsc_third_buy"] = _codes_from_czsc_csv(
        czsc_dir / _CZSC_TEMPLATES["czsc_third_buy"].format(dc=dc)
    )

    # 防御性告警：来源文件缺失会让该线静默记 0 只，需明确提示
    for key, tmpl in fmaps.items():
        if key in ("whitelist", "buffett_wl"):
            continue  # 白名单为三路并集 / 静态文件，单路缺失不告警
        if not (results_dir / tmpl).exists():
            _warn_missing_source(
                label=_SOURCE_LABELS.get(key, key),
                path_display=tmpl,
                date_str=date_str,
                step_hint="第 10 步",
            )
    for key, tmpl in _CZSC_TEMPLATES.items():
        czsc_path = czsc_dir / tmpl.format(dc=dc)
        if not czsc_path.exists():
            _warn_missing_source(
                label=_SOURCE_LABELS.get(key, key),
                path_display=czsc_path.name,
                date_str=date_str,
                step_hint="czsc 步骤",
                prefix="缠论选股线",
            )

    # ── 盘中扫描结果（最新的 intraday_scan_YYYYMMDD_HHMM.json）──────────
    intraday_files = sorted(
        results_dir.glob("intraday_scan_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if intraday_files:
        latest_intraday = intraday_files[0]
        try:
            intraday_data = json.loads(latest_intraday.read_text(encoding="utf-8"))
            intraday_codes: set[str] = set()
            for item in intraday_data.get("results", []):
                if isinstance(item, dict) and item.get("ticker"):
                    # 统一为 6 位裸代码，与其他选股线保持同一代码空间，
                    # 否则 sh.600519 与 600519 会被 build_intersection 当成两只股票。
                    result_ticker = normalize_ticker_key(item["ticker"]).split(".")[-1]
                    if is_bse_code(result_ticker):
                        continue
                    intraday_codes.add(result_ticker)
            result["intraday"] = intraday_codes
            logger.info(
                f'📊 盘中共振来源（{latest_intraday.name}）: {len(intraday_codes)} 只'
            )
        except (json.JSONDecodeError, OSError, KeyError) as e:
            logger.warning(f"⚠️ 盘中共振结果文件解析失败：{latest_intraday.name}，{e}")
            result["intraday"] = set()
    else:
        _warn_missing_source(
            label="盘中共振",
            path_display="outputs/results/intraday_scan_*.json",
            date_str=date_str,
            step_hint="intraday 步骤",
            prefix="盘中共振选股线",
        )
        result["intraday"] = set()

    return result


def _normalize_code(raw: str) -> str | None:
    """把 6 位代码或带前缀 ticker 归一化为带前缀 ticker（北交所返回 None）。

    Args:
        raw: ``600519`` / ``sh.600519`` / ``bj.920001`` 等任一写法。

    Returns:
        归一化后的 ticker（如 ``sh.600519``）；空值或北交所返回 ``None``。
    """
    text = raw.strip()
    if not text:
        return None
    if "." in text:
        prefix, _, code = text.partition(".")
        prefix = prefix.lower()
    else:
        prefix, code = "", text
    code = code.strip()
    if len(code) != 6 or not code.isdigit():
        return None
    if prefix == "bj" or is_bse_code(code):
        return None
    if prefix in {"sh", "sz", "hk"}:
        return f"{prefix}.{code}"
    return normalize_ticker_key(code)


def normalize_source_sets(
    source_sets: dict[str, set[str]],
) -> dict[str, set[str]]:
    """把各选股线代码集合统一为带前缀 ticker，并剔除北交所 / 非法代码。

    Args:
        source_sets: 原始 ``{来源键: 代码集合}``（可能混用裸代码与带前缀写法）。

    Returns:
        归一化后的来源集合，同一来源内已去重。
    """
    normalized: dict[str, set[str]] = {}
    for source, codes in source_sets.items():
        bucket: set[str] = set()
        for raw in codes:
            ticker = _normalize_code(raw)
            if ticker is not None:
                bucket.add(ticker)
        normalized[source] = bucket
    return normalized
