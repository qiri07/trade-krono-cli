"""scripts.universe.constants — 股票池过滤的共享常量与阈值。

纯配置模块，不含业务逻辑，避免循环导入。
"""

from __future__ import annotations

# ── 文件命名 ──────────────────────────────────────────────────────────────
UNIVERSE_FILE_PREFIX = "universe_"

# L3 一次产出、下游直接消费的股票池快照路径可通过环境变量覆盖；
# 未设置时退化为结果目录约定 outputs/results/universe_YYYYMMDD.json。
UNIVERSE_FILE_ENV = "TRADING_KRONO_UNIVERSE_FILE"

# ── 硬门槛默认值 ──────────────────────────────────────────────────────────
# 市值下限按用户要求统一为 20 亿元（原 _utils.MIN_MARKET_CAP_YI=50 仅供
# macd_ma/double_ma 等旧脚本使用，统一前置池按 20 亿执行）。
MIN_LISTING_DAYS = 30
MIN_LISTING_BARS = 20
MAX_SUSPENSION_DAYS_30D = 5
MIN_PRICE = 1.0
MIN_AVG_AMOUNT_20D = 50_000_000.0
MAX_STALE_CALENDAR_DAYS = 5
DEFAULT_MIN_MARKET_CAP_YI = 20.0
# 行情文件最多回看天数（周末/节假日/手动重放时容忍旧文件）
UNIVERSE_MAX_AGE_DAYS = 7

# ── 剔除原因键（供统计与审计）─────────────────────────────────────────────
REASON_LABELS: dict[str, str] = {
    "hk": "港股",
    "bse": "北交所",
    "etf": "ETF",
    "st": "ST/退市",
    "new_listing": "次新",
    "suspended": "停牌",
    "stale": "行情滞后",
    "low_price": "低价",
    "low_market_cap": "市值不足",
    "low_liquidity": "流动性不足",
    "no_data": "无 K 线数据",
    "invalid_code": "代码非法",
    # 分行业财务筛选剔除原因
    "pe_stable_fail": "稳定盈利PE/分位不达标",
    "profit_stable_fail": "扣非净利/现金流不达标",
    "cycle_screen_fail": "周期行业财务筛选不通过",
    "roe_too_low": "长期ROE过低（价值陷阱）",
}

# ── 行业分类映射（akshare 行业名称关键词 → 阵营）────────────────────────────
# 稳定盈利行业：消费 / 医药 / 公用 / 软件
# 关键词覆盖证监会（"C31黑色金属冶炼…"）与申万（"白酒Ⅱ"）两套命名，
# 匹配为子串包含，行业名带代码前缀时同样命中。
STABLE_INDUSTRY_KEYWORDS: tuple[str, ...] = (
    "食品饮料", "食品", "饮料", "白酒", "家用轻工", "纺织服装",
    "商业贸易", "零售", "餐饮旅游", "饰品",
    "医药商业", "中药", "化学制药", "生物制品", "医疗服务", "医疗器械",
    "电力", "燃气", "水务", "水的生产", "供水", "公用事业",
    "软件开发", "计算机设备", "通信设备", "互联网服务", "电子", "电子元件",
)
# 重资产周期行业：钢铁 / 煤炭 / 有色 / 航运 / 化工 / 地产 / 水泥
CYCLE_INDUSTRY_KEYWORDS: tuple[str, ...] = (
    "钢铁", "黑色金属", "冶炼", "煤炭", "有色金属", "航运", "海运",
    "港口", "运输", "汽车",
    "化工", "化学制品", "化纤", "塑料", "橡胶",
    "地产", "房地产", "建筑装饰", "建筑材料", "水泥",
)
