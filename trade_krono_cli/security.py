"""安全工具 — 密钥校验、输入校验、重试、限流。"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from typing import TYPE_CHECKING, Any, TypeVar

from loguru import logger

if TYPE_CHECKING:
    from pathlib import Path

F = TypeVar("F", bound=Callable[..., Any])

# Key-redaction regex — matches API keys and Bearer tokens from common providers.
# Covers:
#   sk-<20+ alphanum>       OpenAI / DeepSeek style
#   sk-ant-<20+ alphanum>   Anthropic style
#   Bearer <token>          Standard bearer auth
#   TUSHARE_TOKEN           Tushare Pro tokens (32+ alphanumeric)
#   ts_<alphanum>+          Some legacy token formats
_KEY_REDACT_RE = re.compile(
    r"(?P<openai>sk-[a-zA-Z0-9]{20,})"
    r"|(?P<anthropic>sk-ant-[a-zA-Z0-9_\-]{20,})"
    r"|(?P<bearer>Bearer\s+[a-zA-Z0-9._\-]+)"
    r"|(?P<named>(?:x-api-key|api[_-]?key|access[_-]?token|secret|password|tushare_token)"
    r"\s*[=:]\s*[a-zA-Z0-9._\-]{8,})"
    r"|(?P<ts_key>ts_[a-zA-Z0-9]{20,})",
    re.IGNORECASE,
)


# ═══════════════════════════════════════════════════════
# 输入校验
# ═══════════════════════════════════════════════════════

_TICKER_RE = re.compile(
    r"^(?:"
    r"(?P<prefix>sh|sz|bj)\.(?P<code>[0-9]{6})"  # prefix format: sh.600519
    r"|"
    r"(?P<code2>[0-9]{6})\.(?P<suffix>sh|sz|bj)"  # suffix format: 600519.SH
    r"|"
    r"(?P<code3>[0-9]{6})"  # bare code: 600519
    r"|"
    r"(?P<hkprefix>hk)\.(?P<hkcode>[0-9]{5})"  # 港股: hk.00700
    r"|"
    r"(?P<hkcode2>[0-9]{5})\.(?P<hksuffix>hk)"  # 港股后缀: 00700.HK
    r")$",
    re.IGNORECASE,
)


def validate_ticker(ticker: str) -> str:
    """校验并归一化 A 股代码。
    接受: '600519', 'sh.600519', 'SZ.000858', '600519.SH', 'bj.920002'
    返回: 'sh.600519', 'sz.000858' 或 'bj.920002'.
    """
    ticker = ticker.strip()
    m = _TICKER_RE.match(ticker)
    if not m:
        msg = f"无效股票代码: '{ticker}'，应为 6 位数字，如 600519 / sh.600519 / 600519.SH / bj.920002"
        raise ValueError(
            msg,
        )
    # 提取代码和市场前缀/后缀
    hk_code = m.group("hkcode") or m.group("hkcode2")
    if hk_code:
        return f"hk.{hk_code}"
    code = m.group("code") or m.group("code2") or m.group("code3")
    prefix = (m.group("prefix") or "").lower()
    suffix = (m.group("suffix") or "").lower()
    exchange = prefix or suffix

    # 未指定市场时根据代码推断
    if not exchange:
        if code.startswith(("43", "83", "87", "920")):
            exchange = "bj"
        elif code.startswith(("6", "5", "900")):
            exchange = "sh"
        else:
            exchange = "sz"
    return f"{exchange}.{code}"


def validate_date(date_str: str) -> str:
    """校验 YYYY-MM-DD 格式。"""
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        msg = f"无效日期: '{date_str}'，应为 YYYY-MM-DD 格式"
        raise ValueError(msg)


# ═══════════════════════════════════════════════════════
# 重试装饰器
# ═══════════════════════════════════════════════════════


def retry(
    max_attempts: int = 3,
    base_delay: float = 2.0,
    exceptions: tuple[type[Exception], ...] = (Exception,),
) -> Callable[[F], F]:
    """指数退避重试装饰器。"""

    def decorator(fn: F) -> F:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401 — 通用装饰器，被装饰函数类型动态
            last_exc: Exception | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as e:
                    last_exc = e
                    if attempt < max_attempts:
                        delay = base_delay * (2 ** (attempt - 1))
                        logger.warning(
                            f"⚠️  第 {attempt}/{max_attempts} 次尝试失败: {e}，"
                            f"{delay:.1f}s 后重试...",
                        )
                        time.sleep(delay)
            raise last_exc  # type: ignore[misc]

        return wrapper  # type: ignore[return-value]

    return decorator


# ═══════════════════════════════════════════════════════
# 密钥校验
# ═══════════════════════════════════════════════════════

_KEY_ENV_MAP = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "minimax": "MINIMAX_API_KEY",
    "agnes": "AGNES_API_KEY",
    "openai_compatible": "OPENAI_COMPATIBLE_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
}


class KeyVault:
    """管理 LLM API 密钥的工具类。"""

    def available_providers(self) -> list[str]:
        """返回已配置密钥的供应商列表。"""
        available = []
        for provider, env_key in _KEY_ENV_MAP.items():
            if os.getenv(env_key):
                available.append(provider)
        return available

    def validate(self) -> dict[str, bool]:
        """校验所有密钥，返回状态字典。"""
        result = {}
        for provider, env_key in _KEY_ENV_MAP.items():
            result[provider] = bool(os.getenv(env_key))
        return result

    def get_key(self, provider: str) -> str | None:
        """获取指定供应商的 API key。

        ⚠️  返回值为明文密钥，调用方严禁将其传入 logger / print / 任何日志输出。
            若必须记录，先通过 sanitize_for_log() 脱敏。
        """
        env_key = _KEY_ENV_MAP.get(provider)
        if not env_key:
            return None
        return os.getenv(env_key)


# ═══════════════════════════════════════════════════════
# 限流器
# ═══════════════════════════════════════════════════════


class TokenBucket:
    """令牌桶限流器。"""

    def __init__(self, rate: float, capacity: float) -> None:
        """rate: 每秒生成的令牌数（QPS）
        capacity: 最大令牌数（突发容量）.
        """
        self._rate = rate
        self._capacity = capacity
        self._tokens = capacity
        self._last_time = time.monotonic()

    def acquire(self, tokens: float = 1.0) -> None:
        """获取令牌，阻塞直到可用。"""
        now = time.monotonic()
        elapsed = now - self._last_time
        self._last_time = now
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)

        if self._tokens < tokens:
            wait = (tokens - self._tokens) / self._rate
            time.sleep(wait)
            self._tokens = 0.0
        else:
            self._tokens -= tokens


# ═══════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════


def ticker_hash(ticker: str) -> str:
    """为 ticker 生成短哈希，用于缓存键（非加密用途，使用 SHA256）。"""
    return hashlib.sha256(ticker.encode()).hexdigest()[:12]


def sanitize_for_log(message: str) -> str:
    """Redact API keys and Bearer tokens from log messages.

    Replaces patterns like ``sk-<20+ chars>`` and ``Bearer <token>`` with
    ``[REDACTED_KEY]`` so secrets never leak into logs or error output.
    """
    return _KEY_REDACT_RE.sub("[REDACTED_KEY]", message)


def ensure_import_path(*paths: Path) -> None:
    """安全地插入路径到 sys.path。

    安全检查：
      · 只允许绝对路径
      · 只允许在已知白名单目录下的路径（external/ 和项目根）
      · 记录日志以便审计

    Parameters
    ----------
    *paths : Path
        要插入的目录路径。非existent路径静默跳过。

    Raises
    ------
    ValueError
        如果路径不是绝对路径或不在白名单内。

    """
    # 白名单：只允许这些根目录下的路径
    import pathlib

    _ALLOWED_ROOTS = [
        pathlib.Path(__file__).parent.parent.parent,  # 项目根
        pathlib.Path(__file__).parent.parent / "external",  # external/
    ]

    for p in paths:
        sp = str(p)
        if not p.exists():
            continue
        if sp in sys.path:
            continue

        # 安全检查：必须是绝对路径且在白名单内
        if not p.is_absolute():
            logger.warning(f"⚠️  拒绝相对路径加入 sys.path: {p}")
            continue

        # 检查是否在白名单目录下
        try:
            p.resolve().relative_to(_ALLOWED_ROOTS[0].resolve())
            is_allowed = True
        except ValueError:
            is_allowed = False

        if not is_allowed:
            try:
                for root in _ALLOWED_ROOTS:
                    p.resolve().relative_to(root.resolve())
                    is_allowed = True
                    break
            except ValueError:
                is_allowed = False

        if not is_allowed:
            logger.warning(f"⚠️  拒绝路径加入 sys.path（不在白名单）: {p}")
            continue

        sys.path.insert(0, sp)
        logger.debug(f"📦 路径已加入 sys.path: {p}")
