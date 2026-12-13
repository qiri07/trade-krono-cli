"""six_dim 选股 — 总市值维度。

负责从 metadata.json 读取总市值，用于市值过滤门槛。

优先从 metadata.json 读取已持久化的 market_cap 字段（由 unified_data_pull
盘后模式写入），缓存缺失时回退到 akshare.stock_zh_a_spot_em 现场拉取。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from loguru import logger

from scripts._utils import load_metadata_index


def fetch_spot_snapshot(
    cache_dir: Path, date_str: str
) -> dict[str, dict[str, float]]:
    """获取全市场快照（总市值等），优先从 metadata.json 读取。

    metadata.json 的 market_cap 字段由 unified_data_pull 盘后模式持久化
    （来源 akshare.stock_zh_a_spot_em 总市值，单位：元）。缺失时回退到
    akshare.stock_zh_a_spot_em 现场拉取并按日缓存。

    Args:
        cache_dir: 缓存目录（``outputs/cache``），保留签名兼容性。
        date_str: 日期字符串（YYYY-MM-DD），用于确定 metadata 日期。

    Returns:
        ``code -> {"market_cap_yi": 总市值, ...}``。
    """
    # 优先从 metadata.json 读取
    meta = load_metadata_index(include_non_astock=False, include_bare_keys=False)
    result: dict[str, dict[str, float]] = {}
    missing_codes: list[str] = []

    for ticker, entry in meta.items():
        if not isinstance(entry, dict):
            continue
        market_cap = entry.get("market_cap")
        if market_cap is None:
            # 提取裸代码
            code = ticker.split(".", 1)[-1] if "." in ticker else ticker
            missing_codes.append(code)
            continue
        code = ticker.split(".", 1)[-1] if "." in ticker else ticker
        try:
            result[code] = {
                "market_cap_yi": float(cast("Any", market_cap)),
            }
        except (TypeError, ValueError):
            missing_codes.append(code)

    if result:
        logger.info(f"📊 总市值：metadata.json 命中 {len(result)} 只")

    # 缺失的股票回退到 akshare
    if missing_codes:
        logger.info(
            f"📊 总市值：metadata 缺失 {len(missing_codes)} 只，回退 akshare 现场拉取"
        )
        try:
            import akshare as ak  # noqa: PLC0415

            df = ak.stock_zh_a_spot_em()
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    code = str(row.get("代码", "")).zfill(6)
                    if code not in missing_codes:
                        continue
                    try:
                        result[code] = {
                            "market_cap_yi": float(row.get("总市值") or 0),
                            "float_cap_yi": float(row.get("流通市值") or 0),
                            "volume_ratio": float(row.get("量比") or 0),
                            "turnover": float(row.get("换手率") or 0),
                        }
                    except (TypeError, ValueError):
                        continue
        except Exception as exc:  # noqa: BLE001 - akshare 网络异常不可控
            logger.warning(f"总市值快照获取失败：{exc}")

    logger.info(f"总市值快照：{len(result)} 只")
    return result
