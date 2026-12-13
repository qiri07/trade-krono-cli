"""scripts._utils.valuation_snapshot — 公共 PE/估值快照缓存。

统一 A 股 PE_TTM 估值快照获取与持久化缓存，供各选股/扫描脚本复用，
避免多处重复实现同花顺 Fuyao API 的 curl 调用。

缓存策略：
  - 持久化到 ``outputs/cache/pe_snapshot_cache.json``，TTL 1 日
  - 命中缓存且未过期时，不发起任何网络请求
  - 缓存缺失/过期时，回退到同花顺 Fuyao API 批量拉取（curl）

调用示例::

    from scripts._utils.valuation_snapshot import fetch_pe_snapshot

    pe_map = fetch_pe_snapshot(["sh.600519", "sz.000858"])
    # {"600519": {"pe": 15.2, "name": "贵州茅台"}, ...}
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

from loguru import logger

from scripts._utils.constants import PE_MAX_TECH
from scripts._utils.ticker import strip_ticker_prefix, ticker_to_thscode
from trade_krono_cli.cache import get_cache  # noqa: E402

# ── 路径常量 ────────────────────────────────────────────────────────────────
_CACHE_DIR = Path("outputs/cache")
_CACHE_FILE = _CACHE_DIR / "pe_snapshot_cache.json"
_TTL_DAYS = 1

# 同花顺 Fuyao 估值快照 API
_FUYAO_BASE = "https://fuyao.aicubes.cn/api/a-share/valuations/snapshot"
_FUYAO_BATCH_SIZE = 50
_CURL_TIMEOUT = 15


def _load_env_for_api_key() -> str:
    """从环境变量读取 Fuyao API Key（HITHINK_FINANCE_API_KEY / FUYAO_API_KEY）。"""
    return os.getenv("HITHINK_FINANCE_API_KEY", "") or os.getenv("FUYAO_API_KEY", "")


def _cache_path() -> Path:
    """返回 PE 快照缓存文件路径。"""
    return _CACHE_FILE


def _load_cache() -> dict[str, dict]:
    """从持久化文件加载 PE 快照缓存；过期/缺失/损坏时返回空字典。"""
    path = _cache_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        cache_date = payload.get("date")
        data = payload.get("data", {})
        if not cache_date or not isinstance(data, dict):
            return {}
        d = datetime.strptime(cache_date, "%Y-%m-%d").date()
        if (datetime.now().date() - d).days > _TTL_DAYS:
            logger.debug(f"PE 快照缓存已过期（{cache_date}，TTL {_TTL_DAYS} 天），将重拉")
            return {}
        return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        logger.debug(f"PE 快照缓存读取失败，将重拉: {exc}")
        return {}


def _save_cache(data: dict[str, dict]) -> None:
    """将 PE 快照结果持久化到缓存文件。"""
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "data": data,
    }
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.debug(f"PE 快照缓存写入失败: {exc}")


def _fetch_from_fuyao(tickers: list[str]) -> dict[str, dict]:
    """通过同花顺 Fuyao API 批量拉取 PE_TTM 与名称。

    Returns
    -------
    dict[str, dict]
        {6位裸代码: {"pe": pe_ttm, "name": stock_name}}，
        PE 缺失/<=0 或请求失败的股票不出现在结果中。
    """
    api_key = _load_env_for_api_key()
    if not api_key:
        logger.warning("HITHINK_FINANCE_API_KEY / FUYAO_API_KEY 未配置，跳过 PE 批量补充")
        return {}

    result: dict[str, dict] = {}
    for i in range(0, len(tickers), _FUYAO_BATCH_SIZE):
        batch_tickers = tickers[i : i + _FUYAO_BATCH_SIZE]
        ths_param = ",".join(ticker_to_thscode(t) for t in batch_tickers)
        url = f"{_FUYAO_BASE}?thscodes={ths_param}"
        try:
            proc = subprocess.run(
                [
                    "curl",
                    "-s",
                    "--max-time",
                    "10",
                    "-w",
                    "\n%{http_code}",
                    url,
                    "-H",
                    f"X-api-key: {api_key}",
                    "-A",
                    "valuation-snapshot/1.0",
                ],
                capture_output=True,
                text=True,
                timeout=_CURL_TIMEOUT,
            )
            stdout = proc.stdout.strip()
            nl = stdout.rfind("\n")
            if nl < 0:
                continue
            body, http_code = stdout[:nl], int(stdout[nl + 1 :])
            if http_code != 200:
                continue
            data = json.loads(body)
            if data.get("code") != 0:
                continue
            for item in data.get("data", {}).get("item", []):
                thscode = item.get("thscode", "")
                # Fuyao 返回 thscode 为 "600519.SH" 格式（代码在前，交易所后缀在后），
                # 与 sh.600519 相反，故取点前的 6 位纯代码作为缓存 key。
                code_key = thscode.split(".", 1)[0] if "." in thscode else thscode
                pe_raw = item.get("pe_ttm")
                name = (item.get("name") or "").strip()
                if pe_raw is None:
                    continue
                try:
                    pe_f = float(pe_raw)
                    if pe_f > 0:
                        result[code_key] = {"pe": pe_f, "name": name}
                except (TypeError, ValueError):
                    pass
        except Exception as exc:
            logger.debug(f"PE 快照批次 {i // _FUYAO_BATCH_SIZE + 1} 失败: {str(exc)[:80]}")
    return result


def fetch_pe_snapshot(
    tickers: list[str],
    *,
    use_cache: bool = True,
) -> dict[str, dict]:
    """获取 A 股股票的 PE_TTM 估值快照（带 1 天持久化缓存）。

    Parameters
    ----------
    tickers : list[str]
        股票代码列表，支持带前缀（sh./sz.）或 6 位裸代码。
    use_cache : bool
        是否启用持久化缓存；缺省 True。缓存命中且未过期时不发网络请求。

    Returns
    -------
    dict[str, dict]
        {6位裸代码: {"pe": pe_ttm, "name": stock_name}}，
        获取失败或 PE 缺失的股票不出现在结果中。
    """
    if not tickers:
        return {}

    # 归一化为 6 位裸代码（Fuyao 返回的 key 也是 6 位裸代码）
    bare_codes: list[str] = []
    seen: set[str] = set()
    for ticker in tickers:
        code = strip_ticker_prefix(ticker)
        if code and code not in seen:
            seen.add(code)
            bare_codes.append(code)

    cached = _load_cache() if use_cache else {}
    missing = [c for c in bare_codes if c not in cached]
    result: dict[str, dict] = {k: v for k, v in cached.items() if k in seen}

    if missing:
        logger.info(f"📊 PE 快照缓存命中 {len(result)}/{len(bare_codes)} 只，需拉取 {len(missing)} 只")
        fresh = _fetch_from_fuyao([f"sh.{c}" if int(c) >= 600000 else f"sz.{c}" for c in missing])
        result.update(fresh)
        if use_cache:
            # 合并回缓存：保留旧缓存中未本次请求的条目，避免覆盖丢失
            merged = dict(cached)
            merged.update(fresh)
            _save_cache(merged)
        # 将 PE_TTM 写入 financial_cache，供统一数据层复用
        from scripts._utils import expected_trading_day  # noqa: PLC0415

        date_str = expected_trading_day()
        cache = get_cache()
        for code, val in fresh.items():
            ticker = f"sh.{code}" if int(code) >= 600000 else f"sz.{code}"
            try:
                cache.set_financial(ticker, date_str, {"pe_ttm": val.get("pe")})
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{ticker} PE 写入 financial_cache 失败: {exc}")
        logger.info(f"  PE API 返回 {len(fresh)}/{len(missing)} 只有效数据")

    return result


# ── 向后兼容别名（原 multi_scan/multi_line_resonance 内部同名私有函数） ──
_fetch_pe_snapshot = fetch_pe_snapshot

__all__ = [
    "fetch_pe_snapshot",
    "PE_MAX_TECH",
]
