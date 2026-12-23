"""trade_krono_cli.data_providers.factory._chain — Provider 链选择逻辑。

职责：
  · 默认降级顺序（default_fallbacks）
  · 实例级 Provider 链（provider_chain）
  · 按 ticker 前缀选最优链（chain_for_ticker）
  · 向后兼容静态入口（provider_chain_for_ticker）
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from typing import Protocol

    class _FactoryLike(Protocol):
        """工厂鸭子类型，供 _chain 使用（避免与 factory 包循环导入）。"""

        primary: str
        fallbacks: list[str]

        def _get_cached_ranked_chain(self, ticker_type: str) -> tuple[list[str], float] | None: ...


def default_fallbacks() -> list[str]:
    """默认降级顺序：akshare → tencent → mootdx → tushare → tonghuashun → efinance → easyquotation → adk → baidu。

    akshare（stock_zh_a_spot_em）作为首选：全市场一次性快照，批量获取效率高；
    网络不可用时自动降级到后续源。tencent（腾讯财经）作为兜底补充源：不封 IP、
    覆盖沪深 A 股 / ETF / 沪深指数且带估值 / 市值 / 换手字段。北交所由 tonghuashun 提供。
    efinance（免费开源，无需 API Key）提供行业、PE(TTM)、PB、毛利率等基础元数据，
    稳定性高、无封 IP 风险，适合作为元数据的主数据源（通过 DATA_PROVIDER=efinance 配置）。
    adk（a-stock-data/adata）作为链尾兜底源。
    baidu（百度股市通）提供历史 PE/PB/市值序列，作为估值维度补充源。
    """
    return [
        "akshare",
        "tencent",
        "mootdx",
        "tushare",
        "tonghuashun",
        "efinance",
        "easyquotation",
        "adk",
        "baidu",
    ]


def provider_chain(factory: _FactoryLike) -> list[str]:
    """返回按优先级排列的完整 Provider 链."""
    return [factory.primary] + [f for f in factory.fallbacks if f != factory.primary]


def chain_for_ticker(factory: _FactoryLike, ticker: str) -> list[str]:
    """根据 ticker 前缀返回本实例的最优 Provider 链。

    使用 ``factory.primary`` / ``factory.fallbacks``（而非全局单例），保证显式构造的
    工厂配置生效；优先使用自适应 benchmark 缓存结果（TTL 10 分钟），
    未缓存或过期时回退到固定顺序。
    北交所（bj.）股票 baostock/mootdx 均不支持，强制优先使用 tonghuashun。
    港股（hk.）股票由 akshare_hk 专属提供，akshare（A股）降级备用。
    """
    base_chain = provider_chain(factory)

    # 北交所特殊处理：tonghuashun 置顶
    if ticker.startswith("bj."):
        if "tonghuashun" in base_chain:
            base_chain.remove("tonghuashun")
        base_chain.insert(0, "tonghuashun")

    # 港股特殊处理：akshare_hk 置顶
    if ticker.startswith("hk."):
        if "akshare_hk" in base_chain:
            base_chain.remove("akshare_hk")
        base_chain.insert(0, "akshare_hk")

    # 尝试使用 cached benchmark 结果
    ticker_type = ticker.split(".", maxsplit=1)[0] if "." in ticker else ticker
    cached = factory._get_cached_ranked_chain(ticker_type)
    if cached is not None:
        ranked_chain = cached[0]
        filtered = [p for p in ranked_chain if p in base_chain]
        extra = [p for p in base_chain if p not in filtered]
        return filtered + extra

    return base_chain


def provider_chain_for_ticker(ticker: str) -> list[str]:
    """向后兼容的静态入口（使用全局工厂单例）。

    新代码请用实例方法 :meth:`chain_for_ticker`，避免自定义 primary/fallbacks
    被全局单例覆盖。
    """
    # 运行时导入避免与 factory 包循环；mypy 在循环导入的半初始化状态下
    # 会看到不完整的 DataProviderFactory，故先过 Any 再还原返回类型。
    from trade_krono_cli.data_providers.factory import get_data_factory

    return cast(
        "list[str]",
        cast("Any", get_data_factory()).chain_for_ticker(ticker),  # Any: 破坏循环导入下的不完整类型推断
    )
