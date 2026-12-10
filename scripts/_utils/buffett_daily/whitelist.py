"""scripts._utils.buffett_daily.whitelist — 动态白名单读写。"""

from __future__ import annotations

from pathlib import Path

from loguru import logger

from trade_krono_cli.config import get_settings  # noqa: PLC0415

_DYNAMIC_WHITELIST_NAME = "buffett_dynamic_whitelist.txt"


def _write_dynamic_whitelist(results_pass: list) -> None:
    """将本次通过筛选的股票代码写入动态白名单文件。

    Parameters
    ----------
    results_pass : list
        通过五闸门的筛选结果列表（元素需具有 .ticker 属性）
    """
    # 排除北交所股票（920 开头的 BJ 代码）
    codes = [
        r.ticker
        for r in results_pass
        if r.ticker and not r.ticker.upper().startswith(("920", "BJ."))
    ]
    results_dir = Path(get_settings().results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    whitelist_path = results_dir / _DYNAMIC_WHITELIST_NAME
    whitelist_path.write_text(",".join(codes), encoding="utf-8")
    logger.info(f"动态白名单已更新：{len(codes)} 只 → {whitelist_path}")


def _write_dynamic_whitelist_from_codes(codes: list[str]) -> None:
    """从代码列表写入动态白名单（简化版本，适用于解析结果文件场景）。

    Parameters
    ----------
    codes : list[str]
        通过筛选的股票代码列表（6位数字）
    """
    # 排除北交所股票（920 开头的 BJ 代码）
    codes = [c for c in codes if not c.upper().startswith(("920", "BJ."))]
    results_dir = Path(get_settings().results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    whitelist_path = results_dir / _DYNAMIC_WHITELIST_NAME
    whitelist_path.write_text(",".join(codes), encoding="utf-8")
    logger.info(f"动态白名单已更新：{len(codes)} 只 → {whitelist_path}")
