"""飞书卡片构建：CI / 每日 / 巴菲特 / 通用文本。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from .utils import _now_cn


def _template(status: Literal["success", "failure", "cancelled"]) -> str:
    """返回状态对应的颜色模板。"""
    return {"success": "green", "failure": "red", "cancelled": "grey"}.get(status, "blue")


def _status_emoji(status: Literal["success", "failure", "cancelled"]) -> str:
    """返回状态对应的 emoji。"""
    return {"success": "✅", "failure": "❌", "cancelled": "⏹️"}.get(status, "⚪")


def build_ci_card(
    status: Literal["success", "failure", "cancelled"],
    branch: str,
    commit: str,
    jobs: str,
    run_url: str,
) -> dict:
    """构建 CI 结果飞书卡片。"""
    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"🔧 trade-krono-cli CI 流水线 · {_status_emoji(status)}",
                },
                "template": _template(status),
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": (
                            f"**项目：** trade-krono-cli &nbsp; **分支：** `{branch}`  "
                            f"**Commit：** `{commit[:8]}`\n"
                            f"**时间：** {_now_cn()}\n"
                            f"**结果：** {jobs}\n"
                            f"[📎 查看 Runs →]({run_url})"
                        ),
                    },
                },
            ],
        },
    }


def build_daily_card(
    status: Literal["success", "failure", "cancelled"],
    date: str,
    tickers: str,
    top3: str,
    run_url: str,
    content: str = "",
) -> dict:
    """构建每日分析结果飞书卡片。"""
    sections = [f"**日期：** {date}  **股票：** {tickers or '全市场自动筛选'}"]
    if top3:
        sections.append(f"**Top 3 推荐：**\n{top3}")
    if content:
        sections.append(f"**📋 分析摘要：**\n{content}")
    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📊 trade-krono-cli 每日投研分析 · {_status_emoji(status)}",
                },
                "template": _template(status),
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {"tag": "lark_md", "content": "\n".join(sections)},
                },
                {"tag": "hr"},
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "📎 查看分析报告"},
                            "url": run_url,
                            "type": "default",
                        },
                    ],
                },
            ],
        },
    }


def build_buffett_card(result_file: str, ai_summary: str = "") -> dict:
    """从巴菲特筛选结果文件构建飞书卡片，可选择追加 AI 核实摘要。

    Parameters
    ----------
    result_file : str
        筛选结果文件路径
    ai_summary : str, optional
        AI 核实摘要文本（Markdown 格式），追加到卡片末尾

    Returns
    -------
    dict
        飞书卡片结构
    """
    path = Path(result_file)
    if not path.exists():
        return {
            "msg_type": "text",
            "text": f"❌ 结果文件不存在: {result_file}",
        }

    content = path.read_text(encoding="utf-8")
    lines = content.split("\n")

    # 解析头部信息
    header = lines[0] if lines else ""
    summary_line = lines[1] if len(lines) > 1 else ""

    # 提取通过数量
    m = re.search(r"通过五闸门.*?共\s*(\d+)\s*只", summary_line)
    pass_count = int(m.group(1)) if m else 0

    # 解析股票列表（跳过表头行）
    stocks: list[dict] = []
    in_table = False
    for line in lines[3:]:
        stripped = line.strip()
        if not stripped:
            continue
        if "--------" in line and not in_table:
            in_table = True
            continue
        if in_table and stripped and not stripped.startswith("失败分布"):
            parts = stripped.split()
            if len(parts) >= 2 and any(c.isdigit() for c in parts[0]):
                stocks.append(
                    {
                        "code": parts[0],
                        "name": parts[1],
                        "pe": parts[2] if len(parts) > 2 else "?",
                        "pb": parts[3] if len(parts) > 3 else "?",
                        "roe": parts[4] if len(parts) > 4 else "?",
                    }
                )
        elif in_table:
            break

    # 构建股票列表文本（仅显示名称，每行三个）
    max_show = min(len(stocks), 80)  # 最多显示80只，避免消息过长
    names = [s["name"] for s in stocks[:max_show]]
    chunks = [names[i : i + 3] for i in range(0, len(names), 3)]
    stock_lines = ["、".join(f"**{n}**" for n in c) for c in chunks]
    if len(stocks) > max_show:
        stock_lines.append(f"... 共 {len(stocks)} 只")
    elif len(stocks) == 0:
        stock_lines.append("（无通过股票）")

    stock_text = "\n".join(stock_lines) if stock_lines else "（无通过股票）"

    # 提取失败统计（按闸门类别汇总，不展开单值明细）
    fail_summary: list[str] = []  # 直接保留的摘要行
    fail_gate_counts: dict[str, int] = {}  # 按闸门汇总计数

    in_fail = False
    for line in lines:
        if "失败分布" in line:
            in_fail = True
            continue
        if not in_fail:
            continue
        if not line.startswith("  "):
            break
        stripped = line.strip()
        # 单值明细行：格式为 "①PE=xxx PB=xxx: 1 只" 或含 None 的单值行
        is_detail = bool(re.match(r"^[①②③④⑤]", stripped)) and ": 1 只" in stripped
        if is_detail:
            gate = stripped[0]
            fail_gate_counts[gate] = fail_gate_counts.get(gate, 0) + 1
        else:
            fail_summary.append(stripped)

    # 将汇总的闸门计数追加到失败统计末尾
    gate_labels = {
        "①": "①PE/PB不达标",
        "②": "②ROE不达标",
        "③": "③负债率不达标",
        "④": "④现金流不达标",
        "⑤": "⑤CAGR不达标",
    }
    for gate, label in gate_labels.items():
        if gate in fail_gate_counts:
            fail_summary.append(f"{label}: {fail_gate_counts[gate]} 只")

    fail_text = "\n".join(fail_summary) if fail_summary else "（无失败统计）"

    # 解析日期
    date_match = re.search(r"(\d{4}-\d{2}-\d{2})", header)
    date_str = date_match.group(1) if date_match else _now_cn()[:10]

    # 构建主内容
    main_content = (
        f"**筛选日期：** {date_str}  "
        f"**通过数量：** {pass_count} 只\n\n"
        f"**通过股票：**\n{stock_text}\n\n"
        f"**失败分布：**\n{fail_text}"
    )

    # 追加 AI 核实摘要
    if ai_summary and ai_summary.strip():
        model_name = os.getenv("AI_VERIFICATION_MODEL", "nemotron-3.5-super-vl-120b-a12b")
        main_content += f"\n\n{'─' * 30}\n**🤖 AI 核实分析（{model_name}）**\n{ai_summary}"

    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📈 巴菲特六闸门筛选结果 · {_status_emoji('success' if pass_count > 0 else 'failure')}",
                },
                "template": "green" if pass_count > 0 else "red",
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": main_content,
                    },
                },
            ],
        },
    }


def build_text_card(content: str, title: str = "通知") -> dict:
    """构建通用文本飞书卡片。

    Parameters
    ----------
    content : str
        消息内容（支持多行）
    title : str
        卡片标题，默认为 "通知"

    Returns
    -------
    dict
        飞书卡片结构
    """
    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"📢 {title}",
                },
                "template": "blue",
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": content,
                    },
                },
            ],
        },
    }
