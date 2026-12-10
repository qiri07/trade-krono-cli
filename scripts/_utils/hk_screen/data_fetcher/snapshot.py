"""scripts._utils.hk_screen.data_fetcher.snapshot — 港股实时快照兜底。

职责：本地元数据缺失关键字段时，回退 akshare 全市场港股实时快照。
"""

from __future__ import annotations

from typing import Any  # 快照行为 Series，类型混杂

from loguru import logger


def fetch_hk_spot_map() -> dict[str, Any]:  # 快照行为 Series，类型混杂
    """获取全市场港股实时快照（本地元数据缺失时兜底）。

    Returns:
        ``{5位代码: 行情行}``；失败返回空字典。
    """
    import time

    import akshare as ak

    logger.info("📊 本地元数据不完整，尝试获取全市场港股实时快照作为兜底...")
    for attempt in range(2):
        try:
            spot_df = ak.stock_hk_spot_em()
            if spot_df is not None and not spot_df.empty:
                spot_map: dict[str, Any] = {}
                for _, row in spot_df.iterrows():
                    code = str(row.get("代码", "")).zfill(5)
                    if code:
                        spot_map[code] = row
                logger.info(f"✅ 获取到 {len(spot_map)} 只港股实时快照")
                return spot_map
        except Exception as e:  # akshare 网络层异常类型不稳定
            logger.warning(f"获取港股实时快照失败（第{attempt + 1}次）: {e}")
            time.sleep(2)
    logger.warning("⚠️  港股实时快照不可用，将仅使用本地数据")
    return {}
