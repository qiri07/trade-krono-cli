#!/usr/bin/env python3
"""数据完整性检查脚本 — 使用正确的pandas pickle格式解码"""

from __future__ import annotations

import sys
from datetime import datetime
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
from loguru import logger

from scripts._utils import CACHE_DB, get_sqlite_conn  # noqa: E402
from trade_krono_cli.kline_quality import audit_kline  # noqa: E402

BACKUP_DIR = CACHE_DB.parent / "backups"


def decode_data(raw: bytes) -> tuple[int, str, str]:
    """解码kline数据，返回(记录数, 首日期, 末日期)"""
    try:
        df = pd.read_pickle(BytesIO(raw))
        if len(df) == 0:
            return 0, "", ""
        # 获取日期范围
        if "timestamps" in df.columns:
            first = str(df["timestamps"].iloc[0])[:10]
            last = str(df["timestamps"].iloc[-1])[:10]
        elif len(df.columns) > 0:
            first_col = df.columns[0]
            first = str(df[first_col].iloc[0])[:10]
            last = str(df[first_col].iloc[-1])[:10]
        else:
            first, last = "", ""
        return len(df), first, last
    except Exception as e:
        logger.warning(f"⚠️  解码缓存数据失败: {e}")
        return -1, "", ""


def main(full_decode: bool = False, quality: bool = True) -> None:
    conn = get_sqlite_conn(CACHE_DB)
    cur = conn.cursor()
    logger.info("📊 数据完整性检查报告")
    logger.info(f"   检查时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 65)
    logger.info("")

    # ── 1. 基础统计 ──────────────────────────────────────────
    logger.info("【1. 基础统计】")
    cur.execute("SELECT COUNT(*), COUNT(DISTINCT ticker) FROM kline_cache")
    total_records, total_tickers = cur.fetchone()
    cur.execute("SELECT MIN(start), MAX(end) FROM kline_cache")
    min_start, max_end = cur.fetchone()
    cur.execute("""
        SELECT COUNT(DISTINCT ticker) FROM kline_cache
        WHERE start <= '2020-12-31' AND end >= '2020-01-01'
    """)
    has_2020 = cur.fetchone()[0]
    logger.info(f"  总记录数:   {total_records}")
    logger.info(f"  股票数:     {total_tickers}")
    logger.info(f"  数据范围:   {min_start} ~ {max_end}")
    logger.info(f"  2020年数据: {has_2020} 只 ({has_2020 * 100 / total_tickers:.1f}%)")
    logger.info("")

    # ── 2. 重复检查 ──────────────────────────────────────────
    logger.info("【2. 重复检查】")
    # 真正的重复：相同 (ticker, start, end, adjustflag, freq) 组合出现多次
    cur.execute("""
        SELECT ticker, start, end, adjustflag, freq, COUNT(*) as cnt
        FROM kline_cache
        GROUP BY ticker, start, end, adjustflag, freq
        HAVING cnt > 1
    """)
    true_dupes = cur.fetchall()
    if true_dupes:
        logger.info(f"  ❌ 发现 {len(true_dupes)} 组真正重复记录:")
        for row in true_dupes[:5]:
            logger.info(f"     {row[0]} start={row[1]} end={row[2]} adj={row[3]} freq={row[4]}: {row[5]}条")
    else:
        logger.info("  ✅ 无真正重复记录（主键组合唯一）")

    # 补充：统计每只股票的行数分布（多条记录正常：不同 adjustflag/日期范围）
    cur.execute("""
        SELECT ticker, COUNT(*) as cnt FROM kline_cache
        GROUP BY ticker HAVING cnt > 1
    """)
    multi_rows = cur.fetchall()
    if multi_rows:
        logger.info(f"  ℹ️  {len(multi_rows)} 只股票有多行记录（正常：不同 adjustflag/日期范围）")
        for row in multi_rows[:5]:
            logger.info(f"     {row[0]}: {row[1]}条")
    logger.info("")

    # ── 3. 空/小数据检查 ─────────────────────────────────────
    logger.info("【3. 空/小数据检查】")
    cur.execute("SELECT COUNT(*) FROM kline_cache WHERE data IS NULL OR LENGTH(data)=0")
    empty = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM kline_cache WHERE LENGTH(data) < 500")
    tiny = cur.fetchone()[0]
    logger.info(f"  NULL/空数据:   {empty} 条")
    logger.info(f"  数据<500字节:  {tiny} 条", end="")
    if tiny > 0:
        cur.execute("SELECT ticker, LENGTH(data) FROM kline_cache WHERE LENGTH(data) < 500 LIMIT 5")
        for t, sz in cur.fetchall():
            logger.info(f"\n     {t}: {sz} bytes")
    else:
        logger.info("")
    logger.info("")

    # ── 4. 各年份覆盖率 ──────────────────────────────────────
    logger.info("【4. 各年份数据覆盖率】")
    for year in range(2020, 2027):
        cur.execute(
            """
            SELECT COUNT(DISTINCT ticker) FROM kline_cache
            WHERE end >= ? AND start <= ?
        """,
            (f"{year}-01-01", f"{year}-12-31"),
        )
        cnt = cur.fetchone()[0]
        pct = cnt * 100 / total_tickers
        bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
        logger.info(f"  {year}年: {cnt:5d}/{total_tickers} ({pct:5.1f}%) {bar}")
    logger.info("")

    # ── 5. 股票类型分布 ──────────────────────────────────────
    logger.info("【5. 股票类型分布】")
    cur.execute("""
        SELECT
            CASE
                WHEN ticker LIKE 'bj.%' THEN '北交所'
                WHEN ticker LIKE 'sh.51%' THEN 'ETF(沪)'
                WHEN ticker LIKE 'sh.58%' THEN 'ETF(沪)'
                WHEN ticker LIKE 'sz.159%' THEN 'ETF(深)'
                WHEN ticker LIKE 'sz.156%' THEN 'ETF(深)'
                WHEN ticker LIKE 'sz.158%' THEN 'ETF(深)'
                WHEN ticker LIKE 'sh.68%' THEN '科创板'
                WHEN ticker LIKE 'sz.30%' THEN '创业板'
                WHEN ticker LIKE 'sh.60%' THEN '上海主板'
                WHEN ticker LIKE 'sz.00%' THEN '深圳主板'
                ELSE '其他'
            END as typ, COUNT(*) as cnt
        FROM kline_cache GROUP BY typ ORDER BY cnt DESC
    """)
    for row in cur.fetchall():
        logger.info(f"  {row[0]}: {row[1]} 只")
    logger.info("")

    # ── 6. 记录数分布（估算数据质量） ────────────────────────
    logger.info("【6. K线记录数分布（通过数据大小估算）】")
    cur.execute("""
        SELECT
            CASE
                WHEN LENGTH(data) < 5000 THEN '< 5KB (异常?)'
                WHEN LENGTH(data) < 20000 THEN '5-20KB (~25-100条)'
                WHEN LENGTH(data) < 50000 THEN '20-50KB (~100-250条)'
                WHEN LENGTH(data) < 100000 THEN '50-100KB (~250-500条)'
                ELSE '> 100KB (>500条)'
            END as size_range, COUNT(*) as cnt
        FROM kline_cache GROUP BY size_range ORDER BY size_range
    """)
    for row in cur.fetchall():
        logger.info(f"  {row[0]}: {row[1]} 只")
    logger.info("")

    # ── 7. 短跨度/特殊状态股票 ───────────────────────────────
    logger.info("【7. 短跨度股票 TOP15】（新上市/停牌/退市/数据异常）")
    cur.execute("""
        SELECT ticker, start, end,
               CAST(julianday(end) - julianday(start) AS INTEGER) as span_days,
               LENGTH(data) as data_len
        FROM kline_cache
        ORDER BY span_days ASC, data_len ASC
        LIMIT 15
    """)
    short_rows = cur.fetchall()
    if short_rows:
        for row in short_rows:
            logger.info(f"  {row[0]}: {row[1]} ~ {row[2]} ({row[3]}天), data={row[4]}B")
    logger.info("")

    # ── 8. 数据解码验证（随机20只） ──────────────────────────
    logger.info("【8. 数据解码验证（随机20只股票）】")
    cur.execute("SELECT ticker, start, end, data FROM kline_cache ORDER BY RANDOM() LIMIT 20")
    valid = 0
    invalid = 0
    for row in cur.fetchall():
        ticker, db_start, db_end, raw = row
        n_records, first_date, last_date = decode_data(raw)
        if n_records > 0:
            logger.info(
                f"  ✅ {ticker}: {db_start}~{db_end}, {n_records}条K线, 首:{first_date}, 末:{last_date}"
            )
            valid += 1
        else:
            logger.info(f"  ❌ {ticker}: 解码失败")
            invalid += 1
    logger.info(f"  解码成功: {valid}/20, 失败: {invalid}/20")
    logger.info("")

    # ── 9. 关键股票抽检 ──────────────────────────────────────
    logger.info("【9. 关键股票完整校验】")
    key_tickers = ["sh.600519", "sz.000858", "sh.601318", "sz.000001", "sh.600000", "sh.601398"]
    for ticker in key_tickers:
        cur.execute("SELECT ticker, start, end, data FROM kline_cache WHERE ticker=?", (ticker,))
        row = cur.fetchone()
        if not row:
            logger.info(f"  ❌ {ticker}: 无记录")
            continue
        _, start, end, raw = row
        n_records, first_date, last_date = decode_data(raw)
        if n_records > 0:
            # 检查数据是否跨越整个范围
            span_ok = (first_date <= start <= last_date) and (first_date <= end <= last_date)
            status = "✅" if span_ok else "⚠️"
            logger.info(
                f"  {status} {ticker}: {start}~{end}, {n_records}条K线, 实际覆盖{first_date}~{last_date}"
            )
        else:
            logger.info(f"  ❌ {ticker}: 解码失败")
    logger.info("")

    # ── 10. 备份状态 ─────────────────────────────────────────
    logger.info("【10. 备份文件状态】")
    backups = sorted(BACKUP_DIR.glob("pipeline_cache_*.db"))
    for bp in backups[-4:]:
        size_mb = bp.stat().st_size / 1024 / 1024
        mtime = datetime.fromtimestamp(bp.stat().st_mtime).strftime("%m-%d %H:%M")
        logger.info(f"  {bp.name}: {size_mb:.1f} MB ({mtime})")
    logger.info("")

    # ── 11. 全量解码验证（可选）──────────────────────────────
    if full_decode:
        logger.info("【11. 全量解码验证（全部标的）】")
        cur.execute("SELECT ticker, data FROM kline_cache ORDER BY ticker")
        all_rows = cur.fetchall()
        valid_all = 0
        invalid_all = 0
        invalid_samples: list[str] = []
        for i, (ticker, raw) in enumerate(all_rows):
            n_records, _, _ = decode_data(raw)
            if n_records > 0:
                valid_all += 1
            else:
                invalid_all += 1
                if len(invalid_samples) < 10:
                    invalid_samples.append(ticker)
            if (i + 1) % 1000 == 0:
                logger.info(f"  已验证 {i + 1}/{len(all_rows)} …")
        logger.info(f"  解码成功: {valid_all}/{len(all_rows)}, 失败: {invalid_all}/{len(all_rows)}")
        if invalid_samples:
            logger.info(f"  失败样例: {', '.join(invalid_samples)}")
        logger.info("")
    else:
        # ── 11. 数据解码验证（随机20只）──────────────────────────
        logger.info("【11. 数据解码验证（随机20只股票）】")
        cur.execute("SELECT ticker, start, end, data FROM kline_cache ORDER BY RANDOM() LIMIT 20")
        valid = 0
        invalid = 0
        for row in cur.fetchall():
            ticker, db_start, db_end, raw = row
            n_records, first_date, last_date = decode_data(raw)
            if n_records > 0:
                logger.info(
                    f"  ✅ {ticker}: {db_start}~{db_end}, {n_records}条K线, 首:{first_date}, 末:{last_date}"
                )
                valid += 1
            else:
                logger.info(f"  ❌ {ticker}: 解码失败")
                invalid += 1
        logger.info(f"  解码成功: {valid}/20, 失败: {invalid}/20")
        logger.info("")

    # ── 12. K 线复权污染体检 ─────────────────────────────────
    quality_jump = 0
    quality_nonpos = 0
    quality_flat = 0
    quality_dup = 0
    quality_samples: list[str] = []
    if quality:
        logger.info("【12. K 线复权污染体检】")
        logger.info("  判据：单日跳变>50% / 非正价格 / 零成交平线占位 / 重复交易日")
        # 只体检前复权（adjustflag='1'）：不复权序列含真实除权跳空，不适用跳变判据。
        cur.execute("SELECT ticker, data FROM kline_cache WHERE adjustflag='1' ORDER BY ticker")
        quality_rows = cur.fetchall()
        for index, (ticker, raw) in enumerate(quality_rows, start=1):
            try:
                frame = pd.read_pickle(BytesIO(raw))
            except (OSError, ValueError, EOFError) as exc:
                logger.debug(f"  {ticker} 体检解码失败: {exc}")
                continue
            result = audit_kline(frame, ticker)
            if result.jump_count:
                quality_jump += 1
            if result.non_positive_prices:
                quality_nonpos += 1
            if result.flat_placeholder_rows:
                quality_flat += 1
            if result.duplicate_timestamps:
                quality_dup += 1
            if result.severe and len(quality_samples) < 10:
                quality_samples.append(f"{ticker}({result.describe()})")
            if index % 2000 == 0:
                logger.info(f"  已体检 {index}/{len(quality_rows)} …")

        logger.info(f"  ❌ 复权跳变:       {quality_jump} 只")
        logger.info(f"  ❌ 非正价格:       {quality_nonpos} 只")
        logger.info(f"  ⚠️  零成交平线行:   {quality_flat} 只")
        logger.info(f"  ❌ 重复交易日:     {quality_dup} 只")
        if quality_samples:
            logger.info(f"  异常样例: {'; '.join(quality_samples)}")
        if quality_jump or quality_nonpos:
            logger.info(
                "  修复方式: uv run python scripts/repair_kline_cache.py --apply"
            )
        else:
            logger.info("  ✅ 未发现价格类污染")
        logger.info("")

    # ── 13. 总结 ─────────────────────────────────────────────
    logger.info("=" * 65)
    issues: list[str] = []
    warnings: list[str] = []

    if true_dupes:
        issues.append(f"真正重复记录 {len(true_dupes)} 组")
    if empty > 0:
        issues.append(f"空数据 {empty} 条")
    if tiny > 0:
        issues.append(f"过小数据 {tiny} 条")
    if total_records != total_tickers:
        issues.append(f"记录数({total_records})≠股票数({total_tickers})")
    if invalid > 0:
        issues.append(f"解码失败 {invalid}/20 只抽样")
    if full_decode and invalid_all > 0:
        issues.append(f"全量解码失败 {invalid_all}/{len(all_rows)} 只")
    if quality_jump > 0:
        issues.append(f"复权基准跳变 {quality_jump} 只")
    if quality_nonpos > 0:
        issues.append(f"非正价格 {quality_nonpos} 只")
    if quality_dup > 0:
        issues.append(f"重复交易日 {quality_dup} 只")
    if quality_flat > 0:
        warnings.append(f"零成交平线占位 {quality_flat} 只")

    if has_2020 < total_tickers * 0.6:
        warnings.append(f"2020年数据覆盖仅 {has_2020 * 100 / total_tickers:.1f}%（新股多属正常）")
    if len(short_rows) > 100:
        warnings.append(f"{len(short_rows)} 只股票数据跨度<1天")

    if issues:
        logger.info(f"❌ 发现问题: {'; '.join(issues)}")
    else:
        logger.info("✅ 数据完整性良好，无重大问题")
    if warnings:
        logger.info(f"⚠️  提示: {'; '.join(warnings)}")
    logger.info("=" * 65)

    conn.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="数据完整性检查脚本")
    parser.add_argument(
        "--full-decode",
        action="store_true",
        help="对全部标的做解码验证（默认仅抽样20只）",
    )
    parser.add_argument(
        "--skip-quality",
        action="store_true",
        help="跳过复权污染体检（全量扫描，约 1 分钟）",
    )
    args = parser.parse_args()
    main(full_decode=args.full_decode, quality=not args.skip_quality)
