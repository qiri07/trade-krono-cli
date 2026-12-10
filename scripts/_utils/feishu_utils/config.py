"""飞书推送配置管理。"""

from __future__ import annotations

import json
from pathlib import Path

from .constants import _DEFAULT_CONFIG


def load_config(
    config_path: str | Path = _DEFAULT_CONFIG,
) -> dict:
    """加载飞书推送配置。

    Parameters
    ----------
    config_path : str | Path
        配置文件路径，默认 ~/.config/feishu-notify/config.json

    Returns
    -------
    dict
        配置字典，包含 webhook_url、app_id、app_secret、channels 等

    Raises
    ------
    FileNotFoundError
        配置文件不存在
    json.JSONDecodeError
        配置文件 JSON 格式错误
    ValueError
        配置文件中既不包含 webhook_url 也不包含 channels
    """
    path = Path(config_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"配置文件不存在: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))

    # 验证必需字段
    if "webhook_url" not in data and not data.get("channels"):
        raise ValueError("配置文件中必须包含 webhook_url 或 channels")

    return data


def get_webhook_url(config: dict, channel: str = "default") -> str:
    """从配置中获取指定频道的 Webhook URL。

    Parameters
    ----------
    config : dict
        配置字典
    channel : str
        频道名称，默认为 "default"

    Returns
    -------
    str
        Webhook URL

    Raises
    ------
    ValueError
        未找到对应频道的 Webhook URL
    """
    # 优先从 channels 中查找
    channels = config.get("channels", {})
    if channel in channels:
        return channels[channel]["webhook_url"]

    # fallback 到根 webhook_url
    url = config.get("webhook_url", "").strip()
    if not url:
        raise ValueError(f"未找到频道 '{channel}' 的 Webhook URL")

    return url
