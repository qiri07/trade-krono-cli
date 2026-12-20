"""脚本股票池过滤规则加载器。

从 YAML 配置文件加载过滤阈值，提供统一接口供步骤调用。
默认从 scripts/universe/rules/filters.yaml 读取，支持通过环境变量
UNIVERSE_RULES_PATH 覆盖路径。
"""

import os
from typing import Any

import yaml

RULES_PATH_ENV = "UNIVERSE_RULES_PATH"
DEFAULT_RULES_PATH = "scripts/universe/rules/filters.yaml"


def _load_rules(path: str | None = None) -> dict[str, Any]:
    """加载规则配置文件。"""
    rules_path = path or os.getenv(RULES_PATH_ENV, DEFAULT_RULES_PATH)
    assert rules_path is not None
    try:
        with open(rules_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        # 返回默认值
        return {
            "min_price_yuan": 3.0,
            "min_market_cap_yi": 20.0,
            "min_health_score": 70.0,
            "enable_industry_screen": True,
        }
    except Exception as exc:
        print(f"Warning: Failed to load rules from {rules_path}: {exc}")
        return {}


# 全局缓存
_rules_cache: dict[str, Any] | None = None


def get_rules() -> dict[str, Any]:
    """获取当前规则配置（带缓存）。"""
    global _rules_cache
    if _rules_cache is None:
        _rules_cache = _load_rules()
    return _rules_cache


def get_min_price_yuan() -> float:
    """获取最低股价阈值（元）。"""
    return float(get_rules().get("min_price_yuan", 3.0))


def get_min_market_cap_yi() -> float:
    """获取最小市值下限（亿元）。"""
    return float(get_rules().get("min_market_cap_yi", 20.0))


def get_min_health_score() -> float:
    """获取最低健康度评分阈值。"""
    return float(get_rules().get("min_health_score", 70.0))


def is_industry_screen_enabled() -> bool:
    """是否启用分行业财务筛选。"""
    return bool(get_rules().get("enable_industry_screen", True))


def get_rules_path() -> str:
    """获取当前规则文件路径。"""
    return os.getenv(RULES_PATH_ENV, DEFAULT_RULES_PATH)
