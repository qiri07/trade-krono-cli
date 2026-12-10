"""同花顺 Provider 核心实现。"""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

from loguru import logger

from trade_krono_cli.data_providers.base import (
    DataProvider,
    KlineData,
    RealtimeQuote,
    StockMetadata,
)
from trade_krono_cli.data_providers.tonghuashun_provider.http_client import (
    _close_session,
    _ensure_session,
    _get,
)
from trade_krono_cli.data_providers.tonghuashun_provider.parsers import (
    _date_to_ms,
    _thscode_to_ticker,
    _ticker_to_thscode,
    fetch_industry_from_akshare,
    fetch_pe_pb_industry_from_tencent,
    parse_kline_data,
    parse_quote_data,
)

if TYPE_CHECKING:
    import requests


class TongHuaShunProvider(DataProvider):
    """同花顺金融数据 API Provider。

    依赖 HITHINK_FINANCE_API_KEY 环境变量（兼容 FUYAO_API_KEY）。
    支持 K 线、行情快照、元数据三种数据维度。
    """

    name = "tonghuashun"
    supports_kline = True
    supports_quote = True
    supports_metadata = True

    # ── 懒加载 ────────────────────────────────────────────────

    _api_key: str = ""
    _initialized: bool = False
    # 复用 HTTP Session，避免每次请求重新建立 TCP 连接（TLS 握手开销）。
    _session: requests.Session | None = None
    _session_lock: threading.Lock = threading.Lock()

    @classmethod
    def _ensure_init(cls) -> None:
        """延迟初始化：检查 API Key 并缓存，同时创建复用的 HTTP Session。"""
        if cls._initialized:
            return
        key = (
            os.getenv("HITHINK_FINANCE_API_KEY", "").strip()
            or os.getenv("FUYAO_API_KEY", "").strip()
        )
        if not key:
            msg = "HITHINK_FINANCE_API_KEY 未配置，请在 .env 中设置同花顺 API Key。"
            raise RuntimeError(msg)
        cls._api_key = key
        cls._initialized = True

    @classmethod
    def _ensure_session_cls(cls) -> requests.Session:
        """获取（懒创建）复用的 requests.Session，带连接池。"""
        # 委托给 http_client 模块的函数，保持测试时 patch 的兼容性
        return _ensure_session()

    @classmethod
    def _close_session_cls(cls) -> None:
        """关闭 HTTP Session（测试/进程退出时调用）。"""
        _close_session()

    # ── 兼容层：测试期望这些为类静态方法 ────────────────────────

    @staticmethod
    def _ticker_to_thscode(ticker: str) -> str | None:
        """sh.600519 → 600519.SH / sz.000858 → 000858.SZ / bj.920002 → 920002.BJ."""
        return _ticker_to_thscode(ticker)

    @staticmethod
    def _thscode_to_ticker(thscode: str) -> str:
        """600519.SH → sh.600519 / 000858.SZ → sz.000858."""
        return _thscode_to_ticker(thscode)

    @staticmethod
    def _date_to_ms(date_str: str) -> int:
        """YYYY-MM-DD → 毫秒时间戳（Asia/Shanghai）。"""
        return _date_to_ms(date_str)

    # ── 核心接口实现 ──────────────────────────────────────────

    def fetch_kline(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
    ) -> KlineData | None:
        """拉取单只标的的历史日 K 线（前复权）。

        Parameters
        ----------
        ticker : str
            股票代码，格式 sh.600519 / sz.000858
        start_date : str
            起始日期 YYYY-MM-DD
        end_date : str
            结束日期 YYYY-MM-DD
        frequency : str
            仅支持 "d"
        adjustflag : str
            "1"=前复权（默认），"2"=后复权

        Returns
        -------
        KlineData | None

        """
        try:
            self._ensure_init()
            # 该端点只提供日线，非日频请求必须返回 None 让工厂降级，
            # 否则会把日线数据当作周线/分钟线写入缓存，造成跨周期污染。
            if frequency not in ("d", "1d"):
                logger.debug(f"{self.name} 不支持 frequency={frequency}，跳过")
                return None
            thscode = _ticker_to_thscode(ticker)
            if not thscode:
                return None

            # adjustflag：0=不复权 / 1=前复权 / 2=后复权（与 baostock 语义一致）
            adjust = {"0": "none", "1": "forward", "2": "backward"}.get(adjustflag, "forward")
            params = {
                "thscode": thscode,
                "interval": "1d",
                "start": _date_to_ms(start_date),
                "end": _date_to_ms(end_date),
                "adjust": adjust,
            }
            data = _get("/api/a-share/prices/historical", params, self._api_key)
            if data is None:
                return None

            parsed = parse_kline_data(data)
            if parsed is None:
                return None

            timestamps, open_list, high_list, low_list, close_list, volume_list, amount_list = parsed

            return KlineData(
                timestamps=timestamps,
                open=open_list,
                high=high_list,
                low=low_list,
                close=close_list,
                volume=volume_list,
                amount=amount_list,
            )
        except RuntimeError:
            raise
        except Exception as e:
            logger.debug(f"{self.name} K 线拉取异常 {ticker}: {str(e)[:200]}")
            return None

    def fetch_quote(self, ticker: str) -> RealtimeQuote | None:
        """获取单只标的的实时行情快照。

        Parameters
        ----------
        ticker : str
            股票代码，格式 sh.600519 / sz.000858

        Returns
        -------
        RealtimeQuote | None

        """
        try:
            self._ensure_init()
            thscode = _ticker_to_thscode(ticker)
            if not thscode:
                return None

            params = {"thscodes": thscode}
            data = _get("/api/a-share/prices/snapshot", params, self._api_key)
            if data is None:
                return None

            parsed = parse_quote_data(data, ticker)
            if parsed is None:
                return None

            return RealtimeQuote(**parsed)
        except RuntimeError:
            raise
        except Exception as e:
            logger.debug(f"{self.name} 行情拉取异常 {ticker}: {str(e)[:100]}")
            return None

    def fetch_metadata(self, ticker: str) -> StockMetadata | None:
        """获取股票基础元数据（名称、交易所、IPO 日期、PE/PB/行业）。

        策略：
          1. 同花顺 search 接口 → IPO 日期
          2. 同花顺财务指标接口 → 盈利能力指标（ROE/毛利率等）
          3. 腾讯财经接口 → PE_TTM / PB / 行业（A 股实时行情）
          4. akshare 实时行情 → 行业补充（腾讯不提供行业时）

        Parameters
        ----------
        ticker : str
            股票代码，格式 sh.600519 / sz.000858

        Returns
        -------
        StockMetadata | None
        """
        try:
            self._ensure_init()
            thscode = _ticker_to_thscode(ticker)
            if not thscode:
                return None

            # ── Step 1: 同花顺 search → IPO 日期 ──────────────────
            ipo_date: str | None = None
            params = {"q": ticker.rsplit(".", maxsplit=1)[-1], "limit": 1}
            data = _get("/api/meta/tickers/search", params, self._api_key)
            if data is not None:
                items = data.get("item", [])
                if items:
                    ipo_date = items[0].get("list_date") or None

            # ── Step 2: 同花顺财务指标 → 仅用于校验，不映射 PE/PB ──────
            # （财务指标接口返回 ROE/毛利率等，不含 PE_TTM / PB）

            # ── Step 3: 腾讯财经接口 → PE_TTM / PB / 行业 ──────────
            pe_ttm: float | None = None
            pb: float | None = None
            industry: str | None = None
            pe_ttm, pb, industry = fetch_pe_pb_industry_from_tencent(thscode)

            # ── Step 4: akshare 降级 → 行业补充（腾讯不提供行业时）──────
            if not industry:
                thscode_part = thscode.split(".")[0]
                industry = fetch_industry_from_akshare(thscode_part)

            return StockMetadata(
                ticker=ticker,
                industry=industry,
                pe_ttm=pe_ttm,
                pb=pb,
                ipo_date=ipo_date,
                out_date=None,
                is_st=False,
                source=self.name,
            )
        except RuntimeError:
            raise
        except Exception as e:
            logger.debug(f"{self.name} 元数据拉取异常 {ticker}: {str(e)[:100]}")
            return None

    def health_check(self) -> bool:
        """尝试拉取贵州茅台的 K 线数据验证连通性。"""
        try:
            self._ensure_init()
            data = _get(
                "/api/a-share/prices/historical",
                {
                    "thscode": "600519.SH",
                    "interval": "1d",
                    "start": _date_to_ms("2026-08-01"),
                    "end": _date_to_ms("2026-08-29"),
                    "adjust": "forward",
                },
                self._api_key,
            )
            return data is not None and bool(data.get("item"))
        except Exception as e:
            logger.debug(f"tonghuashun health check 异常: {e}")
            return False


__all__ = ["TongHuaShunProvider"]
