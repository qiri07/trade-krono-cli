"""scripts._utils.combined_stock_analysis — 综合选股多因子共振分析子模块（包）。

核心逻辑已拆分到子模块：
  - cli：argparse 参数定义
  - helpers：序列化 / 反序列化辅助函数
  - details：load_analyzed_details 明细加载
  - payload：_build_candidate_entry / _build_out_payload / _write_intersection_json
  - main：main() 主流程编排（从 scripts/combined_stock_analysis.py 拆出）

shim 脚本 scripts/combined_stock_analysis.py 仅保留模块级名称绑定，
以保持 `patch.object(scripts.combined_stock_analysis, "name", ...)` 的
monkeypatch 契约与 `uv run python scripts/combined_stock_analysis.py` 的调用方式不变。
"""

from __future__ import annotations

# 模块级名称绑定（供 shim 重导出及测试 monkeypatch）：
from scripts._utils import expected_trading_day, load_metadata_index  # noqa: F401, E402
from scripts.combined_stock_analyze import (  # noqa: F401, E402
    analyze_candidates,
    attach_backtest,
    attach_kronos,
)
from scripts.combined_stock_cards import (  # noqa: F401, E402
    _build_combined_card,
    _get_stock_name_from_metadata,
    _llm_view,
    _push_per_stock,
)
from scripts.combined_stock_collect import (  # noqa: F401, E402
    _SOURCE_LABELS,
    _normalize_code,
    collect_source_sets,
    normalize_source_sets,
)
from scripts.combined_stock_intersect import build_intersection  # noqa: F401, E402
from scripts.combined_stock_models import BacktestView, StockCandidate  # noqa: F401, E402
from scripts.daily_analysis import ai_verify  # noqa: F401, E402
from scripts.feishu_utils import push_feishu  # noqa: F401, E402
from trade_krono_cli.cli_commands.core import _load_env  # noqa: F401, E402
from trade_krono_cli.config import get_settings  # noqa: F401, E402
from trade_krono_cli.domain import KronosForecastResult  # noqa: F401, E402
from trade_krono_cli.factor_clusters import (  # noqa: F401, E402
    build_resonance_result,
    filter_by_resonance,
    get_cluster_weights,
)
from trade_krono_cli.market_state import MarketState, identify_market_state  # noqa: F401, E402
from trade_krono_cli.research_db import get_research  # noqa: F401, E402, PLC0415
from trade_krono_cli.risk_manager import (  # noqa: F401, E402
    SignalType,
    assess_signal_risk,
)

from .cli import build_parser  # noqa: F401
from .details import load_analyzed_details  # noqa: F401
from .helpers import (  # noqa: F401
    _as_float,
    _as_int,
    _backtest_from_payload,
    _kronos_from_payload,
    _serialize_risk_alert,
)
from .main import run  # noqa: F401
from .payload import (  # noqa: F401
    _build_candidate_entry,
    _build_out_payload,
    _write_intersection_json,
)

__all__ = [
    "build_parser",
    "load_analyzed_details",
    "_serialize_risk_alert",
    "_as_float",
    "_as_int",
    "_kronos_from_payload",
    "_backtest_from_payload",
    "_build_candidate_entry",
    "_build_out_payload",
    "_write_intersection_json",
    "run",
    "expected_trading_day",
    "load_metadata_index",
    "analyze_candidates",
    "attach_backtest",
    "attach_kronos",
    "_build_combined_card",
    "_get_stock_name_from_metadata",
    "_llm_view",
    "_push_per_stock",
    "_SOURCE_LABELS",
    "_normalize_code",
    "collect_source_sets",
    "normalize_source_sets",
    "build_intersection",
    "BacktestView",
    "StockCandidate",
    "ai_verify",
    "push_feishu",
    "_load_env",
    "get_settings",
    "KronosForecastResult",
    "build_resonance_result",
    "filter_by_resonance",
    "get_cluster_weights",
    "MarketState",
    "identify_market_state",
    "get_research",
    "SignalType",
    "assess_signal_risk",
]
