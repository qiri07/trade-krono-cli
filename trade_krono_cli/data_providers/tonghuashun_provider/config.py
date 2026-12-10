"""同花顺 Provider 配置常量。"""

from __future__ import annotations

_BASE_URL = "https://fuyao.aicubes.cn"

# 同花顺 API 限流参数（保守值，避免触发 429）
_THS_MAX_PER_SECOND = 2
_THS_MIN_INTERVAL = 0.5

# 环境变量覆盖（测试 / 特殊场景可置 0 关闭等待）
_ENV_MAX_PER_SECOND = "TKC_THS_MAX_PER_SECOND"
_ENV_MIN_INTERVAL = "TKC_THS_MIN_INTERVAL"


__all__ = [
    "_BASE_URL",
    "_THS_MAX_PER_SECOND",
    "_THS_MIN_INTERVAL",
    "_ENV_MAX_PER_SECOND",
    "_ENV_MIN_INTERVAL",
]
