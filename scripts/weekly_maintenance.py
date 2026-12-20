#!/usr/bin/env python3
"""每周数据维护脚本。

定期执行的数据质量维护任务：
1. 修复 K 线复权一致性 (repair_kline_cache --apply --market a)
2. 清理港股 QFQ 异常数据 (clean_hk_qfq --apply)
3. 更新 metadata 缓存 (fetch_reference_data.py)
4. 备份核心数据 (backup_cache.py)
4. 数据完整性检查 (check_data_integrity.py)

建议：配置 cron 每周一晚上 20 点运行
  0 20 * * 1 /path/to/uv run python scripts/weekly_maintenance.py
"""

from __future__ import annotations

import subprocess
import sys

from loguru import logger


def run_cmd(cmd: list[str], description: str, timeout: int = 3600) -> bool:
    """运行命令并返回是否成功。"""
    logger.info(f"🔧 {description}...")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if result.returncode == 0:
            logger.info(f"✅ {description} 完成")
            return True
        else:
            logger.error(f"❌ {description} 失败 (exit {result.returncode}): {result.stderr[:500]}")
            return False
    except subprocess.TimeoutExpired:
        logger.error(f"⏱️ {description} 超时 ({timeout}s)")
        return False
    except Exception as e:
        logger.error(f"💥 {description} 异常: {e}")
        return False


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="每周数据维护")
    parser.add_argument("--skip-repair", action="store_true", help="跳过 K 线复权修复")
    parser.add_argument("--skip-hk-clean", action="store_true", help="跳过港股 QFQ 清理")
    parser.add_argument("--skip-metadata", action="store_true", help="跳过 metadata 更新")
    parser.add_argument("--skip-backup", action="store_true", help="跳过备份")
    parser.add_argument("--skip-check", action="store_true", help="跳过完整性检查")
    parser.add_argument("--dry-run", action="store_true", help="仅打印计划不执行")
    args = parser.parse_args()

    logger.info("=" * 60)
    logger.info("📅 每周数据维护开始")
    logger.info("=" * 60)

    all_ok = True

    # 1. K 线复权修复
    if not args.skip_repair:
        if args.dry_run:
            logger.info("[DRY-RUN] 跳过: repair_kline_cache --apply --market a")
        else:
            ok = run_cmd(
                ["uv", "run", "python", "scripts/repair_kline_cache.py", "--apply", "--market", "a"],
                "K 线复权一致性修复 (A股)",
                timeout=3600,
            )
            all_ok = all_ok and ok

    # 2. 港股 QFQ 清理
    if not args.skip_hk_clean:
        if args.dry_run:
            logger.info("[DRY-RUN] 跳过: clean_hk_qfq --apply")
        else:
            ok = run_cmd(
                ["uv", "run", "python", "scripts/clean_hk_qfq.py", "--apply"],
                "港股 QFQ 异常数据清理",
                timeout=300,
            )
            all_ok = all_ok and ok

    # 3. 更新 metadata 缓存
    if not args.skip_metadata:
        if args.dry_run:
            logger.info("[DRY-RUN] 跳过: fetch_reference_data.py")
        else:
            ok = run_cmd(
                ["uv", "run", "python", "scripts/fetch_reference_data.py"],
                "更新 metadata 缓存 (TTL 24h)",
                timeout=3600,
            )
            all_ok = all_ok and ok

    # 4. 备份核心数据
    if not args.skip_backup:
        if args.dry_run:
            logger.info("[DRY-RUN] 跳过: backup_cache.py")
        else:
            ok = run_cmd(
                ["uv", "run", "python", "scripts/backup_cache.py"],
                "备份核心数据文件",
                timeout=1800,
            )
            all_ok = all_ok and ok

    # 5. 数据完整性检查
    if not args.skip_check:
        if args.dry_run:
            logger.info("[DRY-RUN] 跳过: check_data_integrity.py")
        else:
            ok = run_cmd(
                ["uv", "run", "python", "scripts/check_data_integrity.py"],
                "数据完整性检查",
                timeout=3600,
            )
            all_ok = all_ok and ok

    logger.info("=" * 60)
    if all_ok:
        logger.info("✅ 每周维护全部完成")
    else:
        logger.warning("⚠️ 部分任务失败，请检查日志")
    logger.info("=" * 60)

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
