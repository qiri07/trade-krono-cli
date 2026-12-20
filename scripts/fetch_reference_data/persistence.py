"""元数据持久化与断点续传（从 fetch_reference_data.py 拆分）。

包含 METADATA_FILE、CHECKPOINT_FILE、_load_existing_metadata、
load_checkpoint、save_checkpoint、clear_checkpoint、_atomic_write_json、
metadata_age_hours、refresh_metadata_if_stale、_persist_metadata。
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from pathlib import Path

from loguru import logger

from trade_krono_cli.config import get_settings  # noqa: PLC0415

from .models import _StockMetadata


def _get_metadata_file() -> Path:
    """获取 metadata.json 路径（兼容测试隔离，与 get_cache_db_path 同模式）。"""
    try:
        settings = get_settings()
        return Path(settings.cache_dir) / "metadata.json"
    except Exception as e:
        logger.warning(f"⚠️  获取 metadata 路径失败: {e}，使用默认路径")
        return Path("outputs/cache/metadata.json")


METADATA_FILE = _get_metadata_file()
CHECKPOINT_FILE = Path("outputs/cache/metadata_checkpoint.json")


def _load_existing_metadata() -> dict[str, dict | None]:
    """读取现有 metadata.json；文件不存在或损坏时返回空 dict。

    Returns:
        {归一化 ticker: metadata dict 或 None} 映射
    """
    if not METADATA_FILE.exists():
        return {}
    try:
        data = json.loads(METADATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"⚠️ 读取现有 metadata.json 失败，将全量重建: {str(e)[:80]}")
        return {}


# ── 断点续传 checkpoint ──────────────────────────────────────────────────


def load_checkpoint() -> dict[str, dict | None]:
    """读取 checkpoint 文件；不存在或损坏时返回空 dict。

    Returns:
        {归一化 ticker: metadata dict 或 None} 映射
    """
    if not CHECKPOINT_FILE.exists():
        return {}
    try:
        data = json.loads(CHECKPOINT_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"⚠️ 读取 checkpoint 失败，将全量重拉: {str(e)[:80]}")
        return {}


def _atomic_write_json(path: Path, data: Mapping[str, object]) -> None:
    """原子写 JSON：先写同目录临时文件再 rename，避免其它进程读到半截文件。

    Args:
        path: 目标文件路径。
        data: 待写入的 JSON 映射。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_checkpoint(results: dict[str, dict | None]) -> None:
    """将当前进度原子写入 checkpoint 文件（先写临时文件再 rename，避免写一半损坏）。

    Args:
        results: {归一化 ticker: metadata dict 或 None} 当前已完成的映射
    """
    _atomic_write_json(CHECKPOINT_FILE, results)


def clear_checkpoint() -> None:
    """删除 checkpoint 文件（全量完成时调用）。"""
    try:
        CHECKPOINT_FILE.unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"⚠️ 清除 checkpoint 失败: {e}")


def metadata_age_hours() -> float | None:
    """metadata.json 距上次更新的小时数；文件不存在返回 None。"""
    if not METADATA_FILE.exists():
        return None
    return (time.time() - METADATA_FILE.stat().st_mtime) / 3600.0


def refresh_metadata_if_stale(max_age_hours: float = 24.0) -> bool:
    """metadata.json 超过 max_age_hours 未更新时触发全量刷新。

    每日流程第 1 步调用，保证元数据新鲜（默认 24h 未刷新则重拉全量）。

    Args:
        max_age_hours: 刷新阈值（小时），默认 24。

    Returns:
        True 执行了刷新，False 跳过（够新或异常外无副作用）。
    """
    age = metadata_age_hours()
    if age is not None and age < max_age_hours:
        logger.info(f"✅ metadata.json {age:.1f}h 前已更新（<{max_age_hours:.0f}h），跳过刷新")
        return False
    reason = "不存在" if age is None else f"{age:.1f}h 前更新"
    logger.info(f"📊 metadata.json {reason}，开始全量刷新")
    # TTL 触发时若有 checkpoint（上次中断），自动续传；否则全量重拉
    has_checkpoint = load_checkpoint()
    from .cli import main  # noqa: PLC0415

    main(tickers_input=None, resume=bool(has_checkpoint))
    return True


# ════════════════════════════════════════════════════════════════════════════════
# 原有工具函数（原子写入等）
# ════════════════════════════════════════════════════════════════════════════════


def _persist_metadata(
    results: dict[str, _StockMetadata | None], use_checkpoint: bool = True
) -> None:
    """保存元数据到 JSON（原子写，避免读到半截文件）。

    只保留 A 股（sh./sz. 前缀，非 ETF），过滤港股/北交所/ETF，
    确保 metadata.json 文件体积控制在 5000+ 条 A 股数据。

    Args:
        results: 待持久化的元数据映射
        use_checkpoint: 是否完成后清除 checkpoint，默认 True
    """
    from scripts._utils.ticker import is_etf_ticker

    # 只保留 A 股 ticker（sh./sz. 前缀，非 ETF），过滤港股/北交所/ETF
    astock_results: dict[str, _StockMetadata | None] = {}
    for k, v in results.items():
        if k.startswith(("sh.", "sz.")) and not is_etf_ticker(k):
            astock_results[k] = v
    results = astock_results

    # 清理旧 metadata 中不在当前结果的 key（防止残留数据），仅处理 A 股 key，
    # 避免旧的港股/ETF/北交所 key 被保留为 None 写入新文件
    stale = [
        k
        for k in _load_existing_metadata()
        if k not in results
        and k.startswith(("sh.", "sz."))
        and not is_etf_ticker(k)
    ]
    for k in stale:
        results.setdefault(k, None)

    # 写入前备份 metadata.json，防止误删除/覆盖
    from scripts.backup_cache import backup_all  # noqa: PLC0415

    backup_all(keep=10)

    _atomic_write_json(METADATA_FILE, results)
    logger.info(f"  已保存至: {METADATA_FILE}")

    # 全量模式完成后清除 checkpoint
    if use_checkpoint:
        clear_checkpoint()
        logger.info("  🧹 checkpoint 已清除")
