from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

# ── 告警阈值 ──────────────────────────────────────────────────────────────
PE_MIN: float = 0.0
PE_MAX: float = 50.0
PB_MAX: float = 100.0
DEBT_TO_ASSET_MAX: float = 80.0  # 资产负债率上限（%）
CASH_FLOW_MIN_YI: float = 1.0  # 经营现金流净额下限（亿元）
LIMIT_UP_PCT: float = 9.5  # 涨停涨幅阈值（%）
LIMIT_DOWN_PCT: float = -9.5  # 跌停跌幅阈值（%）
MIN_AVG_AMOUNT_20D_YI: float = 50.0  # 近 20 日日均成交额下限（亿元）
MIN_MARKET_CAP_YI: float = 20.0  # 总市值下限（亿元）
SUSPENSION_MAX_DAYS_30D: int = 5
MAX_STALE_CALENDAR_DAYS: int = 5

# 申万一级行业中属于金融类的证监会行业代码前缀：
# J66 货币金融服务（银行）、J67 资本市场服务（证券）、
# J68 保险业（保险）、J69 其他金融业（非银行金融/综合金融）
# 证监会 J 类（金融业）对应申万一级行业中的金融类，负债率天然较高，
# 不纳入「资产负债率 > 80%」告警。
FINANCIAL_INDUSTRY_PREFIXES: tuple[str, ...] = ("J66", "J67", "J68", "J69")

# 兜底：已知金融股（证监会 J 类金融业）代码集合。
# baostock 行业查询可能返回 None 或非 J 开头代码时，用此集合避免金融股
# 被误按资产负债率 > 80% 告警。格式 sh./sz. + 6 位代码，与 normalize_ticker_key 输出一致。
_KNOWN_FINANCIAL_TICKERS: frozenset[str] = frozenset(
    {
        "sh.600000",  # 浦发银行
        "sh.600036",  # 招商银行
        "sh.601166",  # 兴业银行
        "sh.601318",  # 中国平安
        "sh.601658",  # 邮储银行
        "sh.601985",  # 中信银行
        "sh.601988",  # 中国银行
        "sh.600030",  # 中信证券
        "sh.601702",  # 华泰证券
        "sz.000001",  # 平安银行
    }
)

# 金融相关名称关键词，作为兜底的二级判断（谨慎：仅用于明显金融特征）
_FINANCIAL_NAME_KEYWORDS: tuple[str, ...] = ("银行", "保险", "证券", "信托", "金融", "租赁")

_FUYAO_BASE = "https://fuyao.aicubes.cn"
_FUYAO_HEADERS = {
    "X-api-key": (
        os.getenv("HITHINK_FINANCE_API_KEY", "")
        or os.getenv("FUYAO_API_KEY", "")
    ).strip(),
}

# 状态文件：记录上次运行的告警快照，用于做新增/已恢复对比
STATE_FILE = Path("outputs/results/whitelist_alert_state.json")

_CST = timezone(timedelta(hours=8))
