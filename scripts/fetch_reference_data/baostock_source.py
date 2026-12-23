"""baostock 数据源（从 fetch_reference_data.py 拆分）。

包含 _fetch_baostock_all_metadata、_collect_baostock_metadata。

baostock 的 query_stock_basic 不返回 PE/PB/行业，且逐只查询 7000+ 股票
耗时过长（约 1 小时）。因此改为使用 query_all_stock() 一次批量获取
全部股票的 code/name（约 1 秒），PE/PB/行业/ipo_date/out_date 等字段
保留为 None，可由现有 metadata.json 合并保留，或由后续步骤补充。
"""

from __future__ import annotations

from loguru import logger

from .models import _normalize_ticker_row, _StockMetadata


def _fetch_baostock_all_metadata() -> dict[str, _StockMetadata]:
    """用 baostock 批量获取所有 A 股基本元数据。

    流程：
      1. bs.login()
      2. query_all_stock() 一次获取全部股票的 code/tradeStatus/code_name
      3. bs.logout()

    注意：query_all_stock 不返回 PE/PB/行业/上市日期/退市日期，
    这些字段将保留为 None。建议与现有 metadata.json 合并以保留旧字段。

    Returns:
        {归一化 ticker: metadata dict}，失败时返回空 dict。
    """
    try:
        import baostock as bs  # noqa: PLC0415 - 函数内延迟导入
    except ImportError:
        logger.error("baostock 未安装，无法使用 baostock 数据源")
        return {}

    lg = bs.login()
    if lg.error_code != "0":
        logger.error(f"baostock 登录失败: {lg.error_msg}")
        return {}

    try:
        # 1) 批量获取全部股票列表（code, tradeStatus, code_name），<1 秒
        rs = bs.query_all_stock()
        if rs.error_code != "0":
            logger.error(f"query_all_stock 失败: {rs.error_msg}")
            return {}

        stock_list: list[list[str]] = []
        while rs.next():
            stock_list.append(rs.get_row_data())

        logger.info(f"✅ baostock 批量获取股票列表: {len(stock_list)} 只")

        # 2) 构建元数据映射（仅保留 sh./sz. A 股，过滤指数/北交所等）
        result: dict[str, _StockMetadata] = {}
        skipped = 0

        for row in stock_list:
            code = row[0] if row else ""  # 如 "sh.600519" / "sh.000001"(指数)
            name = str(row[2]).strip() if len(row) > 2 else ""

            # 只保留 sh./sz. 前缀的 A 股（排除指数、北交所等）
            if not code.startswith(("sh.", "sz.")):
                skipped += 1
                continue

            # 裸代码：去掉交易所前缀
            bare_code = code.split(".", 1)[1]

            meta = _normalize_ticker_row(
                bare_code,
                name,
                pe_ttm_raw=None,
                pb_raw=None,
                source="baostock",
                dividend_yield_raw=None,
                industry=None,
                market_cap=None,
                ipo_date=None,
                out_date=None,
                is_st=False,
            )
            if meta is None:
                skipped += 1
                continue
            result[meta["ticker"]] = meta

        logger.info(
            f"✅ baostock 元数据映射完成: {len(result)} 只（跳过 {skipped} 只非 A 股）"
        )
        return result

    finally:
        bs.logout()
        logger.debug("baostock 已登出")


def _collect_baostock_metadata() -> dict[str, _StockMetadata]:
    """baostock 元数据收集入口（与 akshare 源的 _collect_metadata 签名一致）。"""
    return _fetch_baostock_all_metadata()
