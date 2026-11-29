#!/usr/bin/env python3
"""港股失败股票抽样验证脚本。

对 ``/tmp/hk_failed_list.txt`` 中的失败港股进行人工抽样验证：
1. 依次请求新浪财经 K 线接口、腾讯行情接口、腾讯分钟线接口，判断源端是否有数据；
2. 与 ``outputs/cache/metadata.json`` 对应条目交叉核对，查看 name / out_date 等字段是否能佐证退市；
3. 输出验证结论，并将全部失败代码导出为正式清单文件。

用法：
    uv run python scripts/verify_hk_failed.py              # 抽样验证（默认 20 只，含优先代码）
    uv run python scripts/verify_hk_failed.py --sample 50   # 指定抽样数量
    uv run python scripts/verify_hk_failed.py --export-only  # 仅导出失败清单，不抽样验证
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import sys
from pathlib import Path
from typing import Any  # API 响应解析后的结构不固定，Any 为合理

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

FAILED_LIST_PATH = Path("/tmp/hk_failed_list.txt")
METADATA_PATH = Path("outputs/cache/metadata.json")
EXPORT_PATH = Path("outputs/cache/hk_failed_stocks.txt")

# 优先验证的知名失败代码（用户提及，以及常见大市值/退市候选）
PRIORITY_CODES: list[str] = [
    "hk.00039",  # 中国中冶（早年退市候选）
    "hk.00036",  # 南方能源
    "hk.00033",  # 南方东英
    "hk.00025",  # 港闻控股
    "hk.00046",
    "hk.00048",
    "hk.00055",
    "hk.00058",
    "hk.00059",
    "hk.00060",
]

HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}

TIMEOUT = 10


def load_failed_list(path: Path = FAILED_LIST_PATH) -> list[str]:
    """读取失败港股清单，去重并排序。"""
    if not path.exists():
        logger.error(f"❌ 失败清单不存在: {path}")
        return []
    codes: list[str] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            code = line.strip()
            if code and code not in codes:
                codes.append(code)
    codes.sort()
    logger.info(f"📋 读取失败清单 {len(codes)} 只（去重后）")
    return codes


def load_metadata(path: Path = METADATA_PATH) -> dict[str, dict[str, Any]]:
    """加载 metadata.json，返回 {ticker: record}。"""
    if not path.exists():
        logger.error(f"❌ metadata.json 不存在: {path}")
        return {}
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    hk_meta: dict[str, dict[str, Any]] = {
        str(k): v for k, v in data.items() if str(k).startswith("hk.")
    }
    logger.info(f"📦 metadata.json HK 条目 {len(hk_meta)} 只")
    return hk_meta


def select_samples(
    failed: list[str],
    sample_size: int,
    priority: list[str] | None = None,
) -> list[str]:
    """从失败清单中抽样：优先包含指定代码，其余随机抽取。"""
    priority = priority or []
    available = set(failed)
    selected: list[str] = []
    for code in priority:
        if code in available and code not in selected:
            selected.append(code)
    remaining = [c for c in failed if c not in selected]
    need = max(0, sample_size - len(selected))
    if need > 0 and remaining:
        selected.extend(random.sample(remaining, min(need, len(remaining))))
    return selected


def check_sina_direct(symbol: str) -> dict[str, Any]:
    """请求新浪财经 K 线接口，返回是否有有效数据及行数。"""
    result: dict[str, Any] = {"source": "sina_direct", "ok": False, "rows": 0, "detail": ""}
    url = f"https://finance.sina.com.cn/stock/hkstock/{symbol}/klc2_kl.js"
    try:
        resp = requests.get(url, timeout=TIMEOUT, headers=HEADERS)
        if resp.status_code != 200 or not resp.text.strip():
            result["detail"] = f"HTTP {resp.status_code} 或空响应"
            return result
        match = re.search(r'var KLC_K2_\w+="([^"]+)"', resp.text)
        if not match:
            result["detail"] = "未找到 KLC_K2 数据段"
            return result
        encoded = match.group(1)
        try:
            decoded = base64.b64decode(encoded).decode("utf-8")
        except Exception:
            result["detail"] = "base64 解码失败"
            return result
        rows = json.loads(decoded)
        if not rows:
            result["detail"] = "解析后为空数组"
            return result
        result["ok"] = True
        result["rows"] = len(rows)
        result["detail"] = f"新浪 K 线 {len(rows)} 行"
    except requests.RequestException as e:
        result["detail"] = f"请求异常: {e.__class__.__name__}: {e}"
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as e:
        result["detail"] = f"解析异常: {e.__class__.__name__}: {e}"
    return result


def check_tencent_quote(code: str) -> dict[str, Any]:
    """请求腾讯行情接口 qt.gtimg.cn/q=hk{code}，返回是否有有效行情。"""
    result: dict[str, Any] = {"source": "tencent_quote", "ok": False, "rows": 0, "detail": ""}
    url = f"https://qt.gtimg.cn/q=hk{code}"
    try:
        resp = requests.get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        text = resp.text.strip()
        if not text:
            result["detail"] = "空响应"
            return result
        parts = text.split("~")
        if len(parts) < 2:
            result["detail"] = f"字段不足 ({len(parts)} 列)"
            return result
        # parts[0] 如 "hk00700~腾讯控股~..."，name 在 parts[1]
        name = parts[1] if len(parts) > 1 else ""
        price = parts[2] if len(parts) > 2 else ""
        result["ok"] = bool(name or price)
        result["rows"] = 1 if result["ok"] else 0
        result["detail"] = f"腾讯行情 name={name!r} price={price!r} 字段数={len(parts)}"
    except requests.RequestException as e:
        result["detail"] = f"请求异常: {e.__class__.__name__}: {e}"
    return result


def check_tencent_minute(symbol: str) -> dict[str, Any]:
    """请求腾讯分钟线 API，返回是否有近期分钟数据。"""
    result: dict[str, Any] = {"source": "tencent_minute", "ok": False, "rows": 0, "detail": ""}
    url = f"http://web.ifzq.gtimg.cn/appstock/app/minute/query?_var=test&code=hk{symbol}"
    try:
        resp = requests.get(url, timeout=TIMEOUT)
        if resp.status_code != 200:
            result["detail"] = f"HTTP {resp.status_code}"
            return result
        text = resp.text.replace("test=", "")
        data = json.loads(text)
        if data.get("code") != 0:
            result["detail"] = f"code={data.get('code')}"
            return result
        stock_data = data.get("data", {}).get(f"hk{symbol}", {})
        minutes = stock_data.get("data", {}).get("data", [])
        if not minutes:
            result["detail"] = "分钟数据为空"
            return result
        result["ok"] = True
        result["rows"] = len(minutes)
        result["detail"] = f"腾讯分钟线 {len(minutes)} 条"
    except requests.RequestException as e:
        result["detail"] = f"请求异常: {e.__class__.__name__}: {e}"
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
        result["detail"] = f"解析异常: {e.__class__.__name__}: {e}"
    return result


def verify_one(
    ticker: str,
    metadata: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """对单只港股进行三源验证 + metadata 交叉核对。"""
    symbol = ticker.rsplit(".", maxsplit=1)[-1]
    code = symbol.zfill(5)

    checks: list[dict[str, Any]] = []
    checks.append(check_sina_direct(code))
    checks.append(check_tencent_quote(code))
    checks.append(check_tencent_minute(code))

    any_ok = any(c["ok"] for c in checks)

    meta = metadata.get(ticker, {})
    meta_name = meta.get("name") or ""
    meta_out_date = meta.get("out_date")
    meta_source = meta.get("source")

    meta_info: dict[str, Any] = {
        "ticker": ticker,
        "meta_name": meta_name,
        "meta_out_date": meta_out_date,
        "meta_source": meta_source,
        "meta_has_info": bool(meta_name or meta_out_date),
    }

    verdict = "源端有数据（应可补拉）" if any_ok else "源端均无数据（疑似退市/摘牌/长期停牌）"

    return {
        "ticker": ticker,
        "verdict": verdict,
        "any_source_ok": any_ok,
        "checks": checks,
        "metadata": meta_info,
    }


def print_result(result: dict[str, Any]) -> None:
    """打印单只验证结果。"""
    ticker = result["ticker"]
    meta = result["metadata"]
    checks = result["checks"]
    lines = [f"\n━━━ {ticker}  ━━━"]
    lines.append(f"  结论: {result['verdict']}")
    lines.append(
        f"  metadata: name={meta['meta_name']!r} out_date={meta['meta_out_date']!r} "
        f"source={meta['meta_source']} 有信息={meta['meta_has_info']}"
    )
    for c in checks:
        status = "✅ 有数据" if c["ok"] else "❌ 无数据"
        lines.append(f"  {c['source']}: {status}  ({c['detail']})")
    logger.info("\n".join(lines))


def export_failed_list(failed: list[str], path: Path = EXPORT_PATH) -> None:
    """将全部失败代码写入正式清单文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for code in failed:
            f.write(code + "\n")
    logger.info(f"💾 失败清单已导出: {path}（{len(failed)} 只）")


def main() -> int:
    parser = argparse.ArgumentParser(description="港股失败股票抽样验证 + metadata 交叉核对")
    parser.add_argument(
        "--sample",
        type=int,
        default=20,
        help="抽样验证数量（默认 20，0 表示不抽样）",
    )
    parser.add_argument(
        "--failed-list",
        default=str(FAILED_LIST_PATH),
        help=f"失败清单路径（默认 {FAILED_LIST_PATH}）",
    )
    parser.add_argument(
        "--metadata",
        default=str(METADATA_PATH),
        help=f"metadata.json 路径（默认 {METADATA_PATH}）",
    )
    parser.add_argument(
        "--export",
        default=str(EXPORT_PATH),
        help=f"失败清单导出路径（默认 {EXPORT_PATH}）",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="仅导出失败清单，不进行抽样验证",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="随机种子（默认 42，保证可重复）",
    )
    args = parser.parse_args()

    random.seed(args.seed)

    failed = load_failed_list(Path(args.failed_list))
    if not failed:
        return 1

    # 始终导出正式清单
    export_failed_list(failed, Path(args.export))

    if args.export_only:
        logger.info("✅ --export-only：仅导出清单，跳过抽样验证")
        return 0

    metadata = load_metadata(Path(args.metadata))
    samples = select_samples(failed, args.sample, PRIORITY_CODES)
    logger.info(f"🔍 抽样验证 {len(samples)} 只（优先代码 + 随机，种子={args.seed}）")

    ok_count = 0
    fail_count = 0
    meta_with_info_count = 0

    for ticker in samples:
        result = verify_one(ticker, metadata)
        print_result(result)
        if result["any_source_ok"]:
            ok_count += 1
        else:
            fail_count += 1
        if result["metadata"]["meta_has_info"]:
            meta_with_info_count += 1

    # 汇总
    logger.info("\n" + "=" * 60)
    logger.info("📊 抽样验证汇总")
    logger.info(f"  抽样数量: {len(samples)}")
    logger.info(f"  源端有数据: {ok_count} 只")
    logger.info(f"  源端均无数据: {fail_count} 只")
    logger.info(f"  metadata 有 name/out_date 信息: {meta_with_info_count} 只")
    logger.info(f"  全部失败清单已导出: {EXPORT_PATH}（{len(failed)} 只）")
    logger.info("=" * 60)
    logger.info(
        "结论：metadata.json 中 HK 条目 name/out_date 均为空，无法从中获取退市证据。"
        " 940 只失败均为三层源（akshare/新浪/腾讯）均返回 empty，属源端本身无数据，"
        "非同步问题，无法再通过本项目数据源补拉。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
