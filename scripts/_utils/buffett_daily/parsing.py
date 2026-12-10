"""scripts._utils.buffett_daily.parsing — 筛选结果文件解析与 ticker 标准化。"""

from __future__ import annotations

import re
from pathlib import Path

from loguru import logger


def _ticker_to_code(ticker: str) -> str:
    """从带前缀的 ticker 中提取纯数字代码（如 sh.600519 → 600519）。"""
    if "." in ticker:
        return ticker.split(".", 1)[1]
    return ticker


def _normalize_ticker(ticker_code: str) -> str:
    """统一 ticker 前缀：sh. / sz. / bj.。

    Parameters
    ----------
    ticker_code : str
        股票代码，可带交易所后缀或纯数字

    Returns
    -------
    str
        规范化后的 ticker（含交易所前缀）
    """
    if "." in ticker_code:
        return ticker_code  # 已带前缀
    code = ticker_code
    if code.startswith(("6", "5")):
        # 6xx / 5xx（沪市主板 + 科创板 + 沪市 ETF）→ sh.
        # 5x 开头全部为沪市 ETF，不能落入 sz（如 510310 → sh.510310，而非 sz.510310）
        return f"sh.{code}"
    if code.startswith("9"):
        return f"bj.{code}"
    return f"sz.{code}"


def _parse_passing_stocks(result_file: Path) -> list[tuple[str, str]]:
    """解析筛选结果文件，返回 [(raw_code, name), ...]。

    Parameters
    ----------
    result_file : Path
        筛选结果 .txt 文件路径

    Returns
    -------
    list[tuple[str, str]]
        通过筛选的股票列表（原始代码字符串, 名称）
    """
    if not result_file.exists():
        logger.warning(f"结果文件不存在: {result_file}")
        return []

    passing: list[tuple[str, str]] = []
    in_table = False
    separator_seen = False

    with open(result_file, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if "通过五闸门" in stripped:
                continue
            if stripped.startswith("  ---") or "--------" in stripped:
                separator_seen = True
                in_table = True
                continue
            if in_table and separator_seen and stripped and not stripped.startswith("失败"):
                parts = stripped.split()
                if len(parts) >= 2:
                    raw_code = parts[0].split(".")[0]
                    name = parts[1]
                    if raw_code.isdigit() and name:
                        passing.append((raw_code, name))
            if "失败分布" in stripped:
                break
    return passing


def _parse_total_screened(result_file: Path) -> int:
    """从筛选结果文件中解析总样本数量。"""
    if not result_file.exists():
        return 0
    with open(result_file, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if "通过五闸门" in stripped:
                m = re.search(r"共\s*(\d+)\s*只", stripped)
                if m:
                    return int(m.group(1))
    return 0
