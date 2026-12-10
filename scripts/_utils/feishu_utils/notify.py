"""统一飞书通知发送接口。"""

from __future__ import annotations

from loguru import logger

from .cards import build_buffett_card, build_ci_card, build_daily_card, build_text_card
from .config import get_webhook_url
from .webhook import send_feishu


def send_notification(
    mode: str,
    config: dict,
    **kwargs: object,
) -> bool:
    """统一通知发送接口。

    Parameters
    ----------
    mode : str
        通知模式：ci / daily / buffett / text
    config : dict
        配置字典（来自 load_config）
    **kwargs : object
        各模式所需参数：
        - ci: status, branch, commit, jobs, run_url
        - daily: status, date, tickers, top3, run_url, content
        - buffett: result_file
        - text: content, title

    Returns
    -------
    bool
        是否发送成功
    """
    # 获取 Webhook URL
    channel = str(kwargs.get("channel", "default"))
    url = get_webhook_url(config, channel)

    # 根据模式构建卡片
    if mode == "ci":
        payload = build_ci_card(
            status=kwargs["status"],  # type: ignore[arg-type]
            branch=str(kwargs["branch"]),
            commit=str(kwargs["commit"]),
            jobs=str(kwargs["jobs"]),
            run_url=str(kwargs["run_url"]),
        )
    elif mode == "daily":
        payload = build_daily_card(
            status=kwargs["status"],  # type: ignore[arg-type]
            date=str(kwargs["date"]),
            tickers=str(kwargs.get("tickers", "")),
            top3=str(kwargs.get("top3", "")),
            run_url=str(kwargs["run_url"]),
            content=str(kwargs.get("content", "")),
        )
    elif mode == "buffett":
        payload = build_buffett_card(str(kwargs["result_file"]))
    elif mode == "text":
        payload = build_text_card(
            content=str(kwargs["content"]),
            title=str(kwargs.get("title", "通知")),
        )
    else:
        logger.error(f"❌ 未知飞书通知模式: {mode}")
        return False

    secret = config.get("webhook_secret") or config.get("channels", {}).get(channel, {}).get(
        "webhook_secret"
    )
    return send_feishu(url, payload, secret=secret)
