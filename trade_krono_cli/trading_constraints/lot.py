"""trading_constraints.lot — A 股申报单位（最小交易单位）规则。

板块差异：
  - 主板（沪 60x / 深 00x）：最小 100 股，增量 100 股
  - 科创板（688）：最小 200 股，200 股以上可按 1 股递增
  - 创业板（300/301）：最小 100 股，增量 100 股
  - 北交所（bj.）：最小 100 股，增量 1 股（北交所规则，本系统已剔除北交所）

本模块供仓位计算（risk_manager.calculate_position_size）等场景取整使用。
"""

from __future__ import annotations

# 最小申报单位（股）
MAIN_BOARD_MIN_LOT = 100
STAR_MARKET_MIN_LOT = 200


def min_order_lot(ticker: str | None) -> int:
    """返回最小申报单位（股）。

    Parameters
    ----------
    ticker : 股票代码（带前缀或不带均可），None 视为主板

    Returns
    -------
    科创板 688 → 200；其他 → 100
    """
    if ticker is None:
        return MAIN_BOARD_MIN_LOT
    code = ticker.split(".")[-1] if "." in ticker else ticker
    if code.startswith("688"):
        return STAR_MARKET_MIN_LOT
    return MAIN_BOARD_MIN_LOT


def round_shares_to_lot(shares: float, ticker: str | None = None) -> int:
    """把理论股数取整为合规申报股数。

    - 主板：向下取整到 100 股整数倍
    - 科创板：不足 200 股返回 0；≥200 股时向下取整到整数股
      （200 股以上允许 1 股递增）

    Parameters
    ----------
    shares : 理论股数（可小数）
    ticker : 股票代码（用于判断板块），None 视为主板

    Returns
    -------
    合规股数（0 表示不足最小申报单位）
    """
    min_lot = min_order_lot(ticker)
    if shares < min_lot:
        return 0
    if min_lot == STAR_MARKET_MIN_LOT:
        # 科创板：200 股以上按 1 股递增
        return int(shares)
    # 主板/创业板：按 100 股整数倍向下取整
    return int(shares // MAIN_BOARD_MIN_LOT) * MAIN_BOARD_MIN_LOT
