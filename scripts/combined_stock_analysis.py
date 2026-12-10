#!/usr/bin/env python3
"""综合选股汇总结算：多因子共振分析 + AI 核实 + 飞书推送（汇总 + 逐只）。

本文件为向后兼容的薄 CLI shim，仅保留 argparse CLI、main() 入口与
模块级名称绑定，以保持 `patch.object(scripts.combined_stock_analysis,
"name", ...)` 的 monkeypatch 契约与 `uv run python scripts/combined_stock_analysis.py`
的调用方式不变。纯编排逻辑已拆分至
`scripts/_utils/combined_stock_analysis/main.py` 的 `run()`，通过参数注入
接收 shim 的模块级绑定（可被 patch.object 替换）。

10→对当日筛选流程中「多条选股线共有的股票」做因子簇加权共振分析：
  4 大因子簇：价值/质量、趋势动量、结构形态、资金筹码
  每簇内取最强信号，跨簇加权共振 + 跨簇共振加成

用法：
  uv run python scripts/combined_stock_analysis.py
  uv run python scripts/combined_stock_analysis.py --date 2026-10-15 --min-score 0.25
  uv run python scripts/combined_stock_analysis.py --push 0   # 跳过飞书推送
  uv run python scripts/combined_stock_analysis.py --per-stock-push 0  # 跳过逐只推送
  uv run python scripts/combined_stock_analysis.py --kronos 1 --backtest 1  # 卡片含预测+回测
20→"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


from scripts._utils import load_metadata_index  # noqa: F401  (重导出，保持 csa 绑定)
from scripts._utils.combined_stock_analysis.cli import build_parser
from scripts._utils.combined_stock_analysis.details import (
    load_analyzed_details,  # noqa: F401  (重导出)
)
from scripts._utils.combined_stock_analysis.helpers import (
    _serialize_risk_alert,  # noqa: F401  (重导出)
)
from scripts._utils.combined_stock_analysis.main import run
from scripts._utils.combined_stock_analysis.payload import (
    _build_out_payload,  # noqa: F401  (重导出)
)
from scripts.combined_stock_analyze import (  # noqa: F401  (重导出)
    analyze_candidates,
    attach_backtest,
    attach_kronos,
)
from scripts.combined_stock_cards import (  # noqa: F401  (重导出)
    _build_combined_card,
    _llm_view,
    _push_per_stock,
)
from scripts.combined_stock_collect import (  # noqa: F401  (重导出)
    _SOURCE_LABELS,
    collect_source_sets,
    normalize_source_sets,
)
from scripts.combined_stock_intersect import build_intersection  # noqa: F401  (重导出)
from scripts.combined_stock_models import StockCandidate  # noqa: F401  (重导出)
from scripts.daily_analysis import ai_verify  # noqa: F401  (重导出)
from scripts.feishu_utils import push_feishu  # noqa: F401  (重导出)
from trade_krono_cli.cli_commands.core import _load_env  # noqa: F401  (重导出)
from trade_krono_cli.config import get_settings  # noqa: F401  (重导出)
from trade_krono_cli.factor_clusters import (  # noqa: F401  (重导出)
    build_resonance_result,
    filter_by_resonance,
    get_cluster_weights,
)
from trade_krono_cli.market_state import MarketState, identify_market_state  # noqa: F401
from trade_krono_cli.research_db import get_research  # noqa: F401, PLC0415  (重导出)
from trade_krono_cli.risk_manager import SignalType, assess_signal_risk  # noqa: F401  (重导出)


def main() -> None:
    """主流程入口：解析参数，委派给 run() 执行编排逻辑。

    将 shim 的模块级绑定（可被 patch.object 替换）作为参数注入 run()，
    保持 monkeypatch 契约；不再在此处内联纯编排逻辑。
    """
    parser = build_parser()
    args = parser.parse_args()
    run(
        args,
        collect_source_sets=collect_source_sets,
        identify_market_state=identify_market_state,
        analyze_candidates=analyze_candidates,
        ai_verify=ai_verify,
        push_feishu=push_feishu,
        attach_kronos=attach_kronos,
        attach_backtest=attach_backtest,
    )


if __name__ == "__main__":
    main()
