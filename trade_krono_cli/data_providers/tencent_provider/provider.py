"""trade_krono_cli.data_providers.tencent_provider.provider — TencentProvider 类。"""

from __future__ import annotations

from typing import Any

from loguru import logger

import trade_krono_cli.data_providers.tencent_provider as tp  # noqa: PLC0415
from trade_krono_cli.data_providers.base import (
    DataProvider,
    KlineData,
    RealtimeQuote,
    StockMetadata,
)

from .assemble import _assemble_kline
from .constants import _PERIOD_MAP, _TENTINEL_MINUTES
from .quote import _to_tencent_symbol, fetch_quotes_batch


class TencentProvider(DataProvider):
    """腾讯财经数据源实现（实时行情 + K 线 + 估值/市值/换手字段）。"""

    name: str = "tencent"
    supports_kline: bool = True
    supports_quote: bool = True
    supports_metadata: bool = False

    def __init__(self) -> None:
        """初始化腾讯 Provider（含来源熔断冷却状态）。"""
        super().__init__()
        self._host_down_until: dict[str, float] = {}
        self._host_cooldown_sec: float = 120.0  # _TENCENT_HOST_COOLDOWN_SEC

    # ── K 线 ───────────────────────────────────────────────────────────

    def fetch_kline(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
    ) -> KlineData | None:
        """拉取腾讯 K 线。

        Args:
            ticker: 股票代码（已归一化，如 ``sh.600519``）。
            start_date: 起始日期 ``YYYY-MM-DD``。
            end_date: 结束日期 ``YYYY-MM-DD``。
            frequency: 频率，如 ``d`` / ``w`` / ``m`` / ``5min`` / ``15min`` 等。
            adjustflag: 复权口径，``"1"`` 前复权 / ``"2"`` 后复权 / ``"0"`` 无复权。

        Returns:
            KlineData 或 None（频率不支持 / 拉取失败时）。

        Raises:
            ValueError: 北交所代码或复权口径不支持时。
        """
        period = _PERIOD_MAP.get((frequency or "d").strip().lower())
        if period is None:
            logger.debug(f"tencent: 不支持的 K 线频率 {frequency}，跳过")
            return None
        if period in _TENTINEL_MINUTES:
            return self._fetch_tencent_minutes(ticker, period)
        return self._fetch_tencent_daily(ticker, period, str(adjustflag or "1"), start_date, end_date)

    def _fetch_tencent_daily(
        self, ticker: str, period: str, adjustflag: str, start_date: str, end_date: str
    ) -> KlineData | None:
        """拉取日 / 周 / 月 K 线（前复权 / 后复权 / 无复权，含分页）。"""
        if adjustflag not in ("0", "1", "2"):
            raise ValueError(f"tencent: 不支持的复权口径 {adjustflag}")
        symbol = self._to_tencent_symbol(ticker)
        if symbol[:2] == "bj":
            raise ValueError("tencent: 不支持北交所 K 线，请改用 tonghuashun")
        rows = self._fetch_tencent_daily_raw(symbol, period, adjustflag, start_date, end_date)
        kline = _assemble_kline(symbol, rows)
        return kline

    def _fetch_tencent_minutes(self, ticker: str, period: str) -> KlineData | None:
        """拉取分钟 K 线（m1/m5/m15/m30/m60，仅不复权，count ≤ 320）。"""
        symbol = self._to_tencent_symbol(ticker)
        rows = self._fetch_tencent_minutes_raw(symbol, period)
        kline = _assemble_kline(symbol, rows)
        return kline

    # ── 内部工具（供测试 monkeypatch，保持与原版兼容的 patch 契约）──────────

    def _tencent_kline_call(self, path: str, param: str) -> dict[str, Any]:
        """按三个入口顺序拉 K 线，单入口失败后冷却 120s 再换下一个。

        该方法供测试 `patch.object(TencentProvider, "_tencent_kline_call")` 使用，
        直接包含完整逻辑以保证 patch 生效。
        """
        import json
        import time

        from .constants import _TENCENT_HOST_COOLDOWN_SEC, _TENCENT_KLINE_HOSTS

        errors: list[str] = []
        for host in _TENCENT_KLINE_HOSTS:
            if time.time() < self._host_down_until.get(host, 0.0):
                continue
            url = f"{host}{path}"
            try:
                payload = json.loads(tp._tencent_http_get(url, {"param": param}))
            except Exception as exc:  # noqa: BLE001
                errors.append(host)
                self._host_down_until[host] = time.time() + _TENCENT_HOST_COOLDOWN_SEC
                logger.debug(f"tencent K 线 {host}{path} 失败: {exc}")
                continue
            if not isinstance(payload, dict):
                errors.append(host)
                self._host_down_until[host] = time.time() + _TENCENT_HOST_COOLDOWN_SEC
                continue
            if payload.get("msg") == "param error":
                raise ValueError(f"tencent K 线参数错误（区间过长或代码不存在）: {param}")
            data = payload.get("data")
            if isinstance(data, dict) and data:
                return data
            errors.append(host)
            self._host_down_until[host] = time.time() + _TENCENT_HOST_COOLDOWN_SEC
        raise RuntimeError(f"tencent K 线全部入口不可用: {'; '.join(errors)}")

    def _fetch_tencent_daily_raw(
        self, symbol: str, period: str, adjustflag: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        """拉取日 / 周 / 月 K 线原始行数据（内部实现，供类方法调用）。"""
        from datetime import datetime, timedelta

        from .constants import _TENTINEL_SPAN_DAYS
        from .parsers import _tencent_req_num, _tencent_src_date

        if adjustflag not in ("0", "1", "2"):
            raise ValueError(f"tencent: 不支持的复权口径 {adjustflag}")
        adjust = {"1": "qfq", "2": "hfq", "0": ""}.get(adjustflag, "")
        first = _tencent_src_date(start_date) if start_date else None
        last = _tencent_src_date(end_date) if end_date else datetime.now().strftime("%Y-%m-%d")
        windows: list[tuple[str, str, int]] = []
        if first and last:
            first_d = datetime.strptime(first, "%Y-%m-%d").date()
            last_d = datetime.strptime(last, "%Y-%m-%d").date()
            if first_d > last_d:
                raise ValueError(f"tencent: 起始日期 {first} 晚于结束日期 {last}")
            span = _TENTINEL_SPAN_DAYS.get(period, 700)
            cursor = first_d
            while cursor <= last_d:
                stop_d = min(cursor + timedelta(days=span - 1), last_d)
                windows.append((cursor.strftime("%Y-%m-%d"), stop_d.strftime("%Y-%m-%d"), 640))
                cursor = stop_d + timedelta(days=1)
        else:
            windows.append(("", "", 320))
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for window_start, window_end, size in windows:
            data = self._tencent_kline_call(
                "/appstock/app/fqkline/get",
                f"{symbol},{period},{window_start},{window_end},{size},{adjust}",
            )
            node = data.get(symbol)
            key = f"{adjust}{period}" if adjust else period
            items = (
                node.get(key)
                if isinstance(node, dict) and key in node
                else node.get(period)
                if isinstance(node, dict)
                else None
            )
            if not isinstance(items, list):
                raise RuntimeError(f"tencent K 线 {symbol} {period} 返回格式异常")
            for item in items:
                row_date = _tencent_src_date(item[0])
                if window_start and not window_start <= row_date <= window_end:
                    raise RuntimeError(
                        f"tencent K 线 {symbol} 请求 {window_start}~{window_end} 返回 {row_date}"
                    )
                if row_date in seen:
                    raise RuntimeError(f"tencent K 线 {symbol} 日期 {row_date} 重复")
                seen.add(row_date)
                rows.append(
                    {
                        "timestamp": datetime.strptime(row_date, "%Y-%m-%d"),
                        "open": _tencent_req_num(item[1], "open"),
                        "high": _tencent_req_num(item[3], "high"),
                        "low": _tencent_req_num(item[4], "low"),
                        "close": _tencent_req_num(item[2], "close"),
                        "volume": _tencent_req_num(item[5], "volume"),
                    }
                )
        if not rows:
            raise RuntimeError(f"tencent K 线 {symbol} {period} 在所给区间内 0 根")
        if any(min(r["open"], r["high"], r["low"], r["close"]) <= 0 for r in rows):
            raise RuntimeError(f"tencent K 线 {symbol} {period} 价格出现 ≤0（等差复权口径副作用）")
        return rows

    def _fetch_tencent_minutes_raw(self, symbol: str, period: str) -> list[dict[str, Any]]:
        """拉取分钟 K 线原始行数据（内部实现，供类方法调用）。"""
        from datetime import datetime

        from .parsers import _tencent_req_num

        data = self._tencent_kline_call("/appstock/app/kline/mkline", f"{symbol},{period},,,320")
        node = data.get(symbol)
        items = node.get(period) if isinstance(node, dict) else None
        if not isinstance(items, list) or not items:
            raise RuntimeError(f"tencent 分钟线 {symbol} {period} 返回 0 根")
        rows: list[dict[str, Any]] = []
        seen: set[datetime] = set()
        for item in items:
            stamp = datetime.strptime(str(item[0]), "%Y%m%d%H%M")
            if stamp in seen:
                raise RuntimeError(f"tencent 分钟线 {symbol} 时刻 {stamp} 重复")
            seen.add(stamp)
            rows.append(
                {
                    "timestamp": stamp,
                    "open": _tencent_req_num(item[1], "open"),
                    "high": _tencent_req_num(item[3], "high"),
                    "low": _tencent_req_num(item[4], "low"),
                    "close": _tencent_req_num(item[2], "close"),
                    "volume": _tencent_req_num(item[5], "volume"),
                    "turnover_rate_pct": None,
                }
            )
        return rows

    # ── 行情 ────────────────────────────────────────────────────────────

    def fetch_quote(self, ticker: str) -> RealtimeQuote | None:
        """获取腾讯实时行情（PE / PB / 市值 / 换手率 / 涨跌停 / 成交额）。"""
        prefixed = self._to_tencent_symbol(ticker)
        url = f"https://qt.gtimg.cn/q={prefixed}"
        data = tp._tencent_http_get(url, None)
        for key, vals in self._iter_quote_blocks(data):
            if key == prefixed:
                return self._quote_from_values(vals, ticker)
        return None

    def fetch_quotes_batch(
        self,
        tickers: list[str],
        max_workers: int = 8,
    ) -> dict[str, RealtimeQuote]:
        """批量获取实时行情（单次 HTTP 最多 60 只，避免逐票请求）。"""
        del max_workers  # 批内串行，保留参数仅为兼容基类签名
        return fetch_quotes_batch(tickers)

    def fetch_metadata(self, ticker: str) -> StockMetadata | None:
        """腾讯不提供完整基本面元数据，返回 None。"""
        return None

    def health_check(self) -> bool:
        """检查腾讯数据源健康状态（拉取一只股票的实时行情）。"""
        try:
            return self.fetch_quote("sh.600519") is not None
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"tencent health check 异常: {exc}")
            return False

    # ── 内部工具（供测试 monkeypatch）──────────────────────────────────

    def _iter_quote_blocks(self, data: str):
        """把腾讯行情响应拆成 ``[(代码, 字段列表), ...]``。"""
        from .parsers import _iter_quote_blocks as _impl  # noqa: PLC0415

        return _impl(data)

    def _quote_from_values(self, vals: list[str], ticker: str):
        """把腾讯行情字段列表转成 :class:`RealtimeQuote`。"""
        from .parsers import _quote_from_values as _impl  # noqa: PLC0415

        return _impl(vals, ticker)

    def _to_tencent_symbol(self, ticker: str) -> str:
        """归一化 ticker 为腾讯代码格式。"""
        return _to_tencent_symbol(ticker)


__all__ = [
    "TencentProvider",
]
