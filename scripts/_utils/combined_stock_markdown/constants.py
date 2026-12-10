"""combined_stock_markdown 常量与文案。"""

from __future__ import annotations

CLUSTER_LABELS: dict[str, str] = {
    "value_quality": "价值/质量",
    "trend_momentum": "趋势动量",
    "structure": "结构形态",
    "capital_flow": "资金筹码",
}

STATE_LABELS: dict[str, str] = {
    "BULL": "牛市",
    "BEAR": "熊市",
    "SIDEWAYS": "震荡市",
}

STATE_ADVICE: dict[str, str] = {
    "BULL": "牛市环境：趋势动量与资金筹码权重上调，可适度提高仓位、放宽止盈。",
    "BEAR": "熊市环境：价值质量与结构形态权重上调，建议降低仓位、收紧止损、回避追高。",
    "SIDEWAYS": "震荡市环境：四簇权重趋于均衡，建议控制单票仓位、严格执行区间止盈止损。",
}

INDICATOR_LABELS: dict[str, str] = {
    "ma_trend": "均线趋势",
    "ma_slope": "均线斜率",
    "breadth": "市场宽度",
    "volume_trend": "量能趋势",
    "volatility": "波动率",
    "momentum": "动量强度",
}

RISK_LABELS: dict[str, str] = {
    "low": "🟢 低",
    "medium": "🟡 中",
    "high": "🟠 高",
    "extreme": "🔴 极高",
}

RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2, "extreme": 3}
