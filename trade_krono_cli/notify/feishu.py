"""飞书通知模块 — 基于 scripts.feishu_utils 的直接调用实现。

底层不再子进程调用 scripts.feishu_cli.py，而是直接调用 feishu_utils
的卡片构建与 Webhook 发送，统一推送入口。

环境变量：
    FEISHU_WEBHOOK_URL  — Incoming Webhook 地址（备用）
    FEISHU_APP_ID       — 应用 App ID（已废弃，保留参数仅供兼容）
    FEISHU_APP_SECRET   — 应用 App Secret（已废弃，保留参数仅供兼容）

配置优先级：
    1. 显式 webhook_url 参数
    2. ~/.config/feishu-notify/config.json（推荐）

使用方式：
    from trade_krono_cli.notify import send_feishu

    # 发送简单文本
    send_feishu("投研分析完成")

    # 指定频道
    send_feishu("告警消息", channel="alerts")
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, cast

from loguru import logger

import scripts.feishu_utils as feishu_utils

_DEFAULT_CONFIG_PATH = Path.home() / ".config" / "feishu-notify" / "config.json"

CiStatus = Literal["success", "failure", "cancelled"]


def _ci_status(value: object) -> CiStatus:
    """将任意状态值归一化为卡片允许的字面量，非法值回退到 'success'。"""
    if value in ("success", "failure", "cancelled"):
        return cast("CiStatus", value)
    return "success"


def send_feishu(
    content: str,
    webhook_url: str | None = None,
    app_id: str | None = None,
    app_secret: str | None = None,
    mode: Literal["text", "ci", "daily", "buffett"] = "text",
    channel: str = "default",
    **kwargs: object,
) -> bool:
    """发送飞书消息通知。

    Parameters
    ----------
    content : str
        消息正文（text 模式必需，其他模式忽略）
    webhook_url : str | None
        Incoming Webhook 地址（优先于配置文件）
    app_id : str | None
        已废弃，保留仅供兼容
    app_secret : str | None
        已废弃，保留仅供兼容
    mode : Literal["text", "ci", "daily", "buffett"]
        通知模式
    channel : str
        推送频道
    **kwargs : object
        各模式所需参数：
        - text: content（必需），title（可选）
        - ci: status, branch, commit, jobs, run_url
        - daily: status, date, tickers, top3, run_url, content
        - buffett: result_file

    Returns
    -------
    bool
        是否发送成功
    """
    del app_id, app_secret  # 已废弃，保留参数以兼容旧调用

    try:
        if webhook_url:
            config: dict = {"webhook_url": webhook_url}
        else:
            config = feishu_utils.load_config(_DEFAULT_CONFIG_PATH)

        url = feishu_utils.get_webhook_url(config, channel)

        if mode == "text":
            payload = feishu_utils.build_text_card(
                content, title=str(kwargs.get("title", "通知"))
            )
        elif mode == "ci":
            payload = feishu_utils.build_ci_card(
                status=_ci_status(kwargs.get("status")),
                branch=str(kwargs.get("branch", "")),
                commit=str(kwargs.get("commit", "")),
                jobs=str(kwargs.get("jobs", "")),
                run_url=str(kwargs.get("run_url", "")),
            )
        elif mode == "daily":
            payload = feishu_utils.build_daily_card(
                status=_ci_status(kwargs.get("status")),
                date=str(kwargs.get("date", "")),
                tickers=str(kwargs.get("tickers", "")),
                top3=str(kwargs.get("top3", "")),
                run_url=str(kwargs.get("run_url", "")),
                content=str(kwargs.get("content", content)),
            )
        elif mode == "buffett":
            result_file = str(kwargs.get("result_file", ""))
            if not result_file:
                logger.warning("⚠️  buffett 模式缺少 result_file 参数")
                return False
            payload = feishu_utils.build_buffett_card(result_file)
        else:
            logger.warning(f"⚠️  未知模式: {mode}")
            return False

        secret = (
            config.get("webhook_secret")
            or config.get("channels", {}).get(channel, {}).get("webhook_secret")
        )
        return feishu_utils.send_feishu(url, payload, secret=secret)
    except Exception as e:
        logger.error(f"❌ 飞书推送异常: {e}")
        return False
