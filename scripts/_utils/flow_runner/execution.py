"""流程 step 子进程执行：启动、超时整组终止、今日数据量门控、自动备份注入。"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from loguru import logger

from scripts._utils import expected_trading_day
from scripts.flow_steps import (
    DRY_RUN,
    STEPS_WITH_AUTO_BACKUP,
    Step,
)
from trade_krono_cli.config import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _get_today_kline_count() -> int:
    """查询今日（期望交易日）A 股（沪+深）的 K 线记录总数。

    仅统计 ticker 以 "sh." 或 "sz." 前缀的 A 股记录，不包含港股（hk.）
    和北交所（bj.）。若数据库不存在或查询失败，返回 0。
    """
    try:
        settings = get_settings()
        db_path = settings.cache_dir / "pipeline_cache.db"
        if not db_path.exists():
            return 0
        con = sqlite3.connect(str(db_path))
        try:
            today = expected_trading_day()
            cur = con.execute(
                "SELECT COUNT(*) FROM kline_cache "
                "WHERE end=? AND (ticker LIKE 'sh.%' OR ticker LIKE 'sz.%')",
                (today,),
            )
            return cur.fetchone()[0]
        finally:
            con.close()
    except Exception:
        return 0


def run_step(step: Step, dry_run: bool = False) -> int:
    """执行单个 step；返回 exit code（dry_run 时返回 0）。

    每次调用均用 ``time.perf_counter()`` 记录壁钟耗时，并以 loguru 记录
    结构化日志（step / status / rc / duration_s），供流程汇总与排障使用。
    """
    print(f"\n▶ [{step.name}] {step.description}")
    print(f"  $ {step.to_command_str()}")
    if dry_run or DRY_RUN:
        print("  🧪 DRY-RUN: 跳过执行")
        logger.info(f"step={step.name} status=skipped reason=dry_run rc=0 duration_s=0.00")
        return 0
    t0 = time.perf_counter()
    try:
        # start_new_session：让 step 及其子进程处于独立进程组，超时可整组 kill，
        # 避免只杀掉 uv 而 python/DB 写入孙进程变孤儿继续跑（回归：2026-11-12）。
        proc = subprocess.Popen(
            step.command,
            cwd=str(PROJECT_ROOT),
            shell=False,
            start_new_session=True,
            env={**os.environ, "TRADE_KRONO_CROSS_PROCESS_RATE_LIMIT": "1"},
        )
        try:
            rc = proc.wait(timeout=step.timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            duration = time.perf_counter() - t0
            print(
                f"  ⏱️  [{step.name}] 超时（>{step.timeout}s，耗时 {duration:.2f}s），"
                f"已终止进程组，按失败处理"
            )
            logger.info(f"step={step.name} status=timeout rc=124 duration_s={duration:.2f}")
            return 124
        except OSError:
            duration = time.perf_counter() - t0
            logger.info(f"step={step.name} status=start_failed rc=127 duration_s={duration:.2f}")
            return 127
    except OSError as e:
        duration = time.perf_counter() - t0
        print(f"  ✗ [{step.name}] 启动失败: {e}")
        logger.info(
            f"step={step.name} status=start_failed rc=127 duration_s={duration:.2f} error={e}"
        )
        return 127
    duration = time.perf_counter() - t0
    if rc != 0:
        print(f"  ✗ [{step.name}] 失败（exit {rc}，耗时 {duration:.2f}s）")
        logger.info(f"step={step.name} status=failed rc={rc} duration_s={duration:.2f}")
        return rc
    print(f"  ✅ [{step.name}] 成功（耗时 {duration:.2f}s）")
    logger.info(f"step={step.name} status=success rc=0 duration_s={duration:.2f}")
    return rc


def _suppress_auto_backup(step: Step) -> Step:
    """给自带备份的 step 追加 `--no-backup`（本轮已由 backup step 统一备份）。

    Step 为 frozen dataclass，原对象不被改写；幂等：重复调用不叠加。
    """
    if step.name not in STEPS_WITH_AUTO_BACKUP or "--no-backup" in step.command:
        return step
    return replace(step, command=[*step.command, "--no-backup"])
