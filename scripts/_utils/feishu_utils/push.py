"""通过 feishu_cli.py 子进程推送飞书消息。"""

from __future__ import annotations

import subprocess
import sys

from loguru import logger

from .constants import _FEISHU_CLI


def push_feishu(mode: str, **kwargs: object) -> bool:
    """统一调用 feishu_cli.py 子进程推送飞书消息。

    所有脚本的飞书推送均应通过此函数，保证通知格式与调用方式一致。

    Parameters
    ----------
    mode : str
        feishu_cli 子命令：ci / daily / buffett / text
    **kwargs
        对应子命令的参数（键名用下划线，自动转为连字符，见 feishu_cli.py）

    Returns
    -------
    bool
        是否推送成功
    """
    try:
        args: list[str] = [sys.executable, str(_FEISHU_CLI), mode]
        for key, value in kwargs.items():
            if value is not None and str(value).strip():
                args += [f"--{key.replace('_', '-')}", str(value)]
        result = subprocess.run(args, capture_output=True, text=True, timeout=20)
        if result.returncode == 0:
            logger.info(f"✅ 飞书推送成功 [{mode}]")
            return True
        logger.warning(f"⚠️ 飞书推送失败 [{mode}]：{result.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        logger.error(f"❌ 飞书推送超时 [{mode}]")
        return False
    except Exception as e:
        logger.opt(exception=True).error(f"❌ 飞书推送异常 [{mode}]：{e}")
        return False
