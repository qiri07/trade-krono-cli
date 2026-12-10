"""同花顺 Provider HTTP 客户端（Session 管理、请求发送）。"""

from __future__ import annotations

import contextlib
import threading
from typing import Any

import requests

from trade_krono_cli.data_providers.tonghuashun_provider.config import _BASE_URL
from trade_krono_cli.data_providers.tonghuashun_provider.rate_limiter import (
    _ths_wait_for_rate_limit,
)

# 复用 HTTP Session，避免每次请求重新建立 TCP 连接（TLS 握手开销）。
_session: requests.Session | None = None
_session_lock: threading.Lock = threading.Lock()


def _ensure_session() -> requests.Session:
    """获取（懒创建）复用的 requests.Session，带连接池。"""
    global _session
    if _session is None:
        with _session_lock:
            if _session is None:
                sess = requests.Session()
                # 连接池：最大 10 个保持连接，最大 20 个总连接
                adapter = requests.adapters.HTTPAdapter(
                    pool_connections=10,
                    pool_maxsize=20,
                    max_retries=0,  # 由上层 rate_limit/重试策略控制，此处不自动重试
                )
                sess.mount("http://", adapter)
                sess.mount("https://", adapter)
                _session = sess
    return _session


def _close_session() -> None:
    """关闭 HTTP Session（测试/进程退出时调用）。"""
    global _session
    with _session_lock:
        if _session is not None:
            with contextlib.suppress(Exception):
                _session.close()
            _session = None


def _headers(api_key: str) -> dict[str, str]:
    """构建请求头。"""
    return {"X-api-key": api_key}


def _get(path: str, params: dict[str, Any] | None, api_key: str) -> dict | None:
    """发送 GET 请求，返回 ApiResponse.data 或 None。

    使用复用的 requests.Session，避免每次请求重新建立 TCP/TLS 连接。
    """
    _ths_wait_for_rate_limit()
    try:
        url = f"{_BASE_URL}{path}"
        resp = _ensure_session().get(
            url,
            params=params if params is not None else {},
            headers=_headers(api_key),
            timeout=(8, 15),  # connect 8s，read 15s，避免握手阶段长期挂起
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("code") != 0:
            from loguru import logger

            logger.debug(f"ths {path} code={body.get('code')} msg={body.get('message')}")
            return None
        return body.get("data")
    except requests.exceptions.Timeout:
        from loguru import logger

        logger.warning(f"ths 请求超时: {path}")
        return None
    except requests.exceptions.HTTPError as e:
        from loguru import logger

        logger.warning(f"ths HTTP 错误 {path}: {e}")
        return None
    except (ValueError, KeyError) as e:
        from loguru import logger

        logger.debug(f"ths 响应解析失败 {path}: {e}")
        return None


__all__ = [
    "_session",
    "_session_lock",
    "_ensure_session",
    "_close_session",
    "_headers",
    "_get",
]
