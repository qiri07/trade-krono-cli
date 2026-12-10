"""scripts._utils.macd_ma_screener.models — MACD+均线筛选结果数据模型。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MacdMaResult:
    """MACD+均线筛选结果（每只通过股票一条记录）。"""

    ticker: str
    name: str
    close: float
    ma5: float
    ma13: float
    macd: float
    daily_chg_pct: float
    pe_ttm: float | None = None
    market_cap: float | None = None

    def to_dict(self) -> dict[str, object]:
        """转 JSON 可序列化的 dict（与 combined_stock_analysis 读取格式对齐）。"""
        return {
            "ticker": self.ticker,
            "name": self.name,
            "close": self.close,
            "ma5": self.ma5,
            "ma13": self.ma13,
            "macd": self.macd,
            "daily_chg_pct": self.daily_chg_pct,
            "pe_ttm": self.pe_ttm,
            "market_cap": self.market_cap,
        }
