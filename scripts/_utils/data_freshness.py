"""scripts._utils.data_freshness — K 线缓存数据新鲜度检查与复权基准校验。

提供缓存最新日期查询、增量同步触发、数据新鲜度检查以及 K 线复权基准漂移检测。

注意：CACHE_DB、_get_cache_latest_date、_trigger_sync 均通过从 scripts._utils
懒加载读取，以便测试能用 patch("scripts._utils.CACHE_DB") 等方式进行隔离。
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pandas as pd
from loguru import logger

from scripts._utils.universe import get_sqlite_conn


def _default_cache_db() -> Path:
    """返回默认缓存数据库路径，尊重 TRADING_KRONO_CACHE_DIR 环境变量。

    模块加载时先尝试读取 settings，失败时回退到默认路径。
    """
    try:
        from trade_krono_cli.config import get_settings  # noqa: PLC0415

        return Path(get_settings().cache_dir) / "pipeline_cache.db"
    except Exception:
        return Path("outputs/cache/pipeline_cache.db")


def _get_cache_latest_date() -> str | None:
    """获取缓存中最新交易日期。"""
    from scripts._utils import (
        CACHE_DB,  # noqa: PLC0415 — 延迟导入以支持 patch scripts._utils.CACHE_DB
    )

    if not CACHE_DB.exists():
        return None
    try:
        conn = get_sqlite_conn(CACHE_DB)
        latest = conn.execute("SELECT MAX(end) FROM kline_cache").fetchone()[0]
        conn.close()
        return latest
    except Exception:
        return None


# CACHE_DB 在 scripts._utils.__init__ 中定义并重导出，以便 patch 取效；
# 此处不在模块级绑定，避免与 __init__ 的 CACHE_DB 形成两份副本。


def _trigger_sync() -> bool:
    """触发增量同步（tonghuashun 主，多源 fallback），返回是否成功。"""
    project_root = Path(__file__).resolve().parent.parent
    try:
        result = subprocess.run(
            ["uv", "run", "python", "scripts/check_and_sync_cache.py"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if result.returncode == 0:
            return True
        logger.warning(
            "⚠️  增量同步返回码 %s：%s", result.returncode, result.stderr.strip()[:200]
        )
        return False
    except subprocess.TimeoutExpired:
        logger.warning("⚠️  增量同步超时（>30min）")
        return False
    except FileNotFoundError:
        logger.warning("⚠️  无法找到 uv，跳过自动同步")
        return False


def check_data_freshness(
    logger_fn: Callable[[str], None] | None = None,
) -> str:
    """检查 K 线缓存数据是否已更新至预期日期，未达标则自动触发增量同步.

    Parameters
    ----------
    logger_fn : callable | None
        日志函数，接受 (msg: str) -> None；为 None 时使用 loguru logger。

    Returns
    -------
    str
        状态描述，如 "✅ 缓存已更新至 2026-09-24"、"⚠️ 缓存较旧，触发增量同步中..." 等
    """
    log = logger_fn or logger.debug

    # 延迟导入以避免与 __init__ 的循环导入，并支持 patch scripts._utils.* 进行测试隔离
    from scripts._utils import (  # noqa: PLC0415
        _get_cache_latest_date,
        _get_expected_date,
        _trigger_sync,
    )

    expected = _get_expected_date()
    latest = _get_cache_latest_date()

    if latest is None:
        log("⚠️  缓存为空，触发增量同步...")
        if _trigger_sync():
            latest = _get_cache_latest_date() or "未知"
            return f"✅ 同步完成，最新日期: {latest}"
        return "❌ 同步失败，继续执行但数据可能不完整"

    if latest >= expected:
        return f"✅ 缓存已更新至 {latest}"

    log(f"⚠️  缓存较旧（最新 {latest}，期望 {expected}），触发增量同步...")
    if _trigger_sync():
        latest = _get_cache_latest_date() or latest
        return f"✅ 同步完成，最新日期: {latest}"

    log("⚠️  同步失败，继续执行但数据可能不完整")
    return f"⚠️  缓存较旧（最新 {latest}，期望 {expected}），已尝试同步但失败"


def check_kline_regime(ticker: str, kline: pd.DataFrame, window: int = 20) -> None:
    """校验 K 线最近 window 日的复权基准一致性.

    不同数据源（tonghuashun 前复权 / baostock 前复权）的复权基准会随拉取时间漂移，
    同一只股票的历史段与增量段可能混入两套复权体系，导致最近某日出现 -50%~-94%
    的非交易性跳变（实际是复权基准切换而非真实除权）。本函数检测最近 window 日
    内相邻收盘的涨跌幅绝对值，超过 A 股单日 ±11% 涨跌停限制（含 ST ±5%、新股 ±44%）
    的合理上界即判定为复权基准漂移。

    真实除权日：除权跳空一般 ≤ 30%（大盘股分红），且伴随 volume/amount 正常，
    但本函数不区分真实除权与基准漂移 —— 两者在纯 K 线视角下都表现为"价格体系切换"，
    都应触发数据重拉（用单一数据源重新对齐），由上层决定重拉策略。

    Args:
        ticker: 股票代码（带前缀，用于日志）
        kline: 至少含 close 列的 DataFrame（timestamps/date 列需可解析）
        window: 校验最近多少个交易日（默认 20）

    Raises:
        DataInconsistencyError: 最近 window 日内出现单日涨跌幅绝对值 > 50% 的跳变
            （真实 A 股除权/复权或数据源漂移都会落入此区间，新股首日除外）
    """
    if kline is None or len(kline) < 2:
        return

    # 惰性导入：trade_krono_cli.errors 会触发 trade_krono_cli/__init__，
    # 而后者（经 market_state）反向导入 scripts._utils，模块级导入会形成循环导入。
    from trade_krono_cli.errors import DataInconsistencyError  # noqa: PLC0415

    ts_col = "timestamps" if "timestamps" in kline.columns else "date"
    df = kline.copy()
    if ts_col in df.columns:
        df[ts_col] = pd.to_datetime(df[ts_col], errors="coerce")
        df = df.sort_values(ts_col).reset_index(drop=True)
    close = pd.to_numeric(df["close"], errors="coerce")
    if close.dropna().empty:
        return

    tail = close.iloc[-window:]
    if len(tail) < 2:
        return
    pct = tail.pct_change().abs()
    for i in range(1, len(tail)):
        p = pct.iloc[i]
        if pd.notna(p) and p > 0.50:
            date = (
                str(df[ts_col].iloc[-window + i])[:10] if ts_col in df.columns else "n/a"
            )
            msg = (
                f"K线复权基准漂移 {ticker}: {date} 单日涨跌幅 {p * 100:.1f}% "
                f"(close={tail.iloc[i]:.2f} prev={tail.iloc[i - 1]:.2f})，"
                f"疑似不同数据源复权体系混入，需重拉对齐"
            )
            raise DataInconsistencyError(msg)


__all__ = [
    "_default_cache_db",
    "_get_cache_latest_date",
    "_trigger_sync",
    "check_data_freshness",
    "check_kline_regime",
]
