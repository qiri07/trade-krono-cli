"""Universe Engine — 多阶段 A 股市场范围发现与过滤。

编排流程：
  Provider.get_universe()           → ~5300 A 股（只含实时 + 估值字段）
      ↓
  _merge_with_metadata()             → metadata.json 补全稳定字段（全局加载一次）
      ↓
  StaticFilterStage                 → 排除 ST/停牌/次新   ~4500
      ↓
  FundamentalFilterStage            → 排除 PE/PB/市值异常  ~2000
      ↓
  FactorFilterStage                 → 排除低流动性        ~500
      ↓
  list[str]                         → 送入 TA / Kronos

数据源分层（单一来源，不重复拉取）：
  Provider（API 每次拉取，不缓存）：
    price, volume, volume_ratio, turnover_rate  ← 实时变动
    pe, pb, market_cap                          ← 日频变动
  metadata.json（全局加载一次，24h TTL）：
    name, industry, is_st, ipo_date, dividend_yield  ← 低频变动
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from trade_krono_cli.configs.filters import FilterConfig
    from trade_krono_cli.universe.stages import FilterStage

from trade_krono_cli.universe.provider import (
    UniverseProvider,
    get_universe_provider,
)
from trade_krono_cli.universe.stages.factor import FactorFilterStage
from trade_krono_cli.universe.stages.fundamental import FundamentalFilterStage
from trade_krono_cli.universe.stages.rules import FilterRulesStage
from trade_krono_cli.universe.stages.static import StaticFilterStage

# ── 缓存路径 ──────────────────────────────────────────────────────────────────

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "outputs" / "cache" / "universe"


# ── UniverseEngine ────────────────────────────────────────────────────────────


class UniverseEngine:
    """A 股市场范围发现引擎。

    通过多阶段管道从全市场 A 股中逐层过滤，最终产出让 TA/Kronos 消费的股票列表。

    数据源分层：
      - Provider 只填充实时 + 估值字段（API 每次拉取，不缓存）
      - metadata.json 全局加载一次（24h TTL），填充稳定字段
      - 两层合并后不再重复拉取

    用法：
        engine = UniverseEngine.from_config(filter_config)
        tickers = engine.run(eval_date="2026-08-13")
    """

    def __init__(
        self,
        provider: UniverseProvider,
        stages: list[FilterStage],
        cache_dir: Path | None = None,
        cache_ttl_hours: int = 24,
    ) -> None:
        self._provider = provider
        self._stages = stages
        self._cache_dir = cache_dir or CACHE_DIR
        self._cache_ttl_hours = cache_ttl_hours

    # ── 工厂方法 ─────────────────────────────────────────────────────────────

    @classmethod
    def from_config(
        cls,
        filter_config: FilterConfig,
        universe_source: str = "akshare",
        cache_dir: Path | None = None,
        cache_ttl_hours: int = 24,
    ) -> UniverseEngine:
        """从 FilterConfig 构建 UniverseEngine。

        Parameters
        ----------
        filter_config : FilterConfig
            包含 universe_source, market_cap_range, pe_range 等字段
        universe_source : str
            数据源名称，默认 "akshare"
        cache_dir : Path, optional
            缓存目录
        cache_ttl_hours : int
            缓存有效期（小时），默认 24

        """
        provider = get_universe_provider(
            universe_source,
            populate_market_cap=universe_source in ("mootdx", "tonghuashun"),
        )
        if provider is None:
            provider = get_universe_provider("akshare")
        if provider is None:
            msg = f"无法初始化 UniverseProvider，source={universe_source!r}"
            raise ValueError(msg)

        stages: list = []

        # Stage 1: 静态过滤（ST / 停牌 / 次新）
        from trade_krono_cli.configs.abnormality import AbnormalityConfig

        abnormality = AbnormalityConfig()
        # 从 filter_config 推断异常配置（兼容旧字段）
        stages.append(
            StaticFilterStage(
                exclude_st=filter_config.exclude_st,
                skip_suspended=True,
                skip_new_stock=abnormality.skip_new_stock,
                new_stock_min_days=abnormality.new_stock_min_days,
                exclude_low_price=filter_config.exclude_low_price,
                low_price_threshold=filter_config.low_price_threshold,
            ),
        )

        # Stage 2: 基本面过滤
        stages.append(
            FundamentalFilterStage(
                market_cap_range=filter_config.market_cap_range,
                market_cap_min=filter_config.market_cap_min,
                pe_range=filter_config.pe_range,
                pb_range=filter_config.pb_range,
                min_pb=filter_config.min_pb,
                industry_whitelist=filter_config.industry_whitelist,
                industry_blacklist=filter_config.industry_blacklist,
            ),
        )

        # Stage 2.5: 自定义规则过滤（filter_rules）
        if filter_config.filter_rules:
            stages.append(FilterRulesStage(rules=filter_config.filter_rules))

        # Stage 3: 因子过滤（流动性）
        stages.append(
            FactorFilterStage(
                min_volume_ratio=filter_config.min_volume_ratio,
                min_turnover_rate=filter_config.min_turnover_rate,
                min_volume=filter_config.min_volume,
            ),
        )

        return cls(
            provider=provider,
            stages=stages,
            cache_dir=cache_dir,
            cache_ttl_hours=cache_ttl_hours,
        )

    # ── 主入口 ───────────────────────────────────────────────────────────────

    def run(self, eval_date: str = "") -> list[str]:
        """执行完整市场范围发现流程。

        Parameters
        ----------
        eval_date : str
            评估日期（YYYY-MM-DD），用于缓存键生成；
            空字符串表示使用当前日期。

        Returns
        -------
        list[str]
            通过所有阶段过滤的股票代码列表（归一化格式）

        """
        date_key = eval_date or _today_str()
        cache_key = self._cache_key(date_key)

        # 当过滤条件需要 market_cap / volume 数据时，跳过缓存以确保数据最新
        if self._cache_requires_refresh():
            logger.info("⚠️  当前过滤条件需要实时市值/成交量数据，跳过缓存重新拉取")
        else:
            cached = self._load_cache(cache_key, date_key)
            if cached is not None:
                return cached

        # 执行管道
        tickets = self._provider.get_universe()
        if not tickets:
            logger.warning("UniverseProvider 返回空列表")
            return []

        # metadata 优先：用本地 metadata.json 补全稳定字段（全局加载一次）
        tickets = self._merge_with_metadata(tickets)

        logger.info(f"🚀 UniverseEngine: 初始市场 {len(tickets)} 只 A 股")

        for stage in self._stages:
            tickets = stage.filter(tickets)
            if not tickets:
                logger.warning(f"Stage {stage.name} 过滤后为空，终止")
                break

        tickers = [t.ticker for t in tickets]

        # 写入缓存
        self._save_cache(cache_key, tickers, date_key)

        logger.info(f"✅ UniverseEngine 完成: {len(tickets)} 只股票进入候选池")
        return tickers

    def _merge_with_metadata(self, tickets: list[Any]) -> list[Any]:
        """用 metadata.json 补全 ticket 中的稳定字段。

        数据源分层（单一来源，不重复拉取）：
          - metadata 字段（name, industry, is_st, ipo_date, dividend_yield）：
            metadata.json 为唯一来源，全局加载一次，24h TTL
          - Provider 字段（price, volume, volume_ratio, turnover_rate, pe, pb, market_cap）：
            API 每次拉取，不缓存

        Args:
            tickets: Provider 返回的原始 ticket 列表（稳定字段为空）。

        Returns:
            合并后的 ticket 列表（原地修改）。
        """
        try:
            from scripts._utils.metadata import load_metadata_index

            metadata = load_metadata_index()
        except Exception as exc:
            logger.debug(f"metadata 加载失败，跳过合并: {exc}")
            return tickets

        if not metadata:
            return tickets

        merged_count = 0
        for ticket in tickets:
            bare = ticket.ticker.split(".")[-1]
            meta = metadata.get(ticket.ticker) or metadata.get(bare) or {}
            if not isinstance(meta, dict):
                continue

            changed = False

            # ── 稳定字段：metadata 为唯一来源 ──
            meta_name = meta.get("name")
            if isinstance(meta_name, str) and meta_name and not ticket.name:
                ticket.name = meta_name
                changed = True

            meta_industry = meta.get("industry")
            if isinstance(meta_industry, str) and meta_industry and not ticket.industry:
                ticket.industry = meta_industry
                changed = True

            meta_is_st = meta.get("is_st")
            if isinstance(meta_is_st, bool) and meta_is_st and not ticket.is_st:
                ticket.is_st = True
                changed = True

            meta_ipo = meta.get("ipo_date")
            if isinstance(meta_ipo, str) and meta_ipo and not ticket.ipo_date:
                ticket.ipo_date = meta_ipo
                changed = True

            meta_div = meta.get("dividend_yield")
            if meta_div is not None and ticket.dividend_yield is None:
                div_val = _safe_float(meta_div)
                if div_val is not None:
                    ticket.dividend_yield = div_val
                    changed = True

            if changed:
                merged_count += 1

        if merged_count:
            logger.info(f"📦 metadata 合并: {merged_count}/{len(tickets)} 只补全了稳定字段")

        return tickets

    def _cache_requires_refresh(self) -> bool:
        """判断当前过滤配置是否需要跳过缓存（依赖 market_cap / volume 数据时）。"""
        for stage in self._stages:
            if hasattr(stage, "market_cap_min") and stage.market_cap_min is not None:
                return True
            if hasattr(stage, "pe_range") and stage.pe_range is not None:
                return True
            if hasattr(stage, "pb_range") and stage.pb_range is not None:
                return True
            if hasattr(stage, "min_pb") and stage.min_pb is not None:
                return True
            if hasattr(stage, "min_volume") and stage.min_volume is not None:
                return True
            if hasattr(stage, "min_volume_ratio") and stage.min_volume_ratio is not None:
                return True
            if hasattr(stage, "min_turnover_rate") and stage.min_turnover_rate is not None:
                return True
        return False

    # ── 缓存 ─────────────────────────────────────────────────────────────────

    def _cache_key(self, date_key: str) -> str:
        """基于 provider name + stages 配置 + 日期生成缓存键（非加密用途，使用 SHA256）。"""
        parts = [
            self._provider.name,
            str([s.name for s in self._stages]),
            date_key,
        ]
        raw = "|".join(parts)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def _cache_path(self, key: str) -> Path:
        return self._cache_dir / f"{key}.json"

    def _load_cache(self, key: str, date_key: str) -> list[str] | None:
        path = self._cache_path(key)
        if not path.exists():
            return None
        try:
            age_hours = (time.time() - path.stat().st_mtime) / 3600
            if age_hours > self._cache_ttl_hours:
                logger.debug(f"Universe cache expired ({age_hours:.1f}h)")
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            tickers = data.get("tickers", [])
            logger.info(f"📦 Universe cache hit: {len(tickers)} tickers (age={age_hours:.1f}h)")
            return tickers
        except Exception as e:
            logger.debug(f"Universe cache load failed: {e}")
            return None

    def _save_cache(self, key: str, tickers: list[str], date_key: str) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(
                {"date": date_key, "count": len(tickers), "tickers": tickers},
                ensure_ascii=False,
            )
            self._cache_path(key).write_text(payload, encoding="utf-8")
        except Exception as e:
            logger.debug(f"Universe cache save failed: {e}")

    # ── 内省 ─────────────────────────────────────────────────────────────────

    def stage_summary(self) -> list[dict]:
        """返回各阶段的描述信息。"""
        return [{"name": s.name, "class": s.__class__.__name__} for s in self._stages]


# ── 便捷函数 ──────────────────────────────────────────────────────────────────


def get_universe(
    filter_config: FilterConfig,
    universe_source: str = "akshare",
    eval_date: str = "",
) -> list[str]:
    """便捷函数：从 FilterConfig 直接获取宇宙列表。

    等价于 UniverseEngine.from_config(...) 的速写。
    """
    engine = UniverseEngine.from_config(filter_config, universe_source=universe_source)
    return engine.run(eval_date=eval_date)


def _safe_float(value: object) -> float | None:
    """安全地将 metadata 中的 object 值转为 float，失败返回 None。"""
    if value is None:
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _today_str() -> str:
    from datetime import date

    return date.today().strftime("%Y-%m-%d")
