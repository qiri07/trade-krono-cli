"""data_providers.baostock_provider — baostock 数据源实现。

封装现有 baostock 调用逻辑，适配 DataProvider 接口。
保留原有的 login/logout、限流、缓存兼容等特性。
"""

from __future__ import annotations

import atexit
import re
import socket
import threading
from datetime import datetime

from loguru import logger

from trade_krono_cli.data_providers.base import (
    DataProvider,
    KlineData,
    RealtimeQuote,
    StockMetadata,
)
from trade_krono_cli.security import validate_date, validate_ticker
from trade_krono_cli.utils.st_cache import cached

# baostock 模块级状态（保持与 data.py 原有的全局状态兼容）
_bs = None
_HAS_BS = False
_bs_logged_in = False
_bs_semaphore: threading.Semaphore = threading.Semaphore(3)
# Semaphore 允许有限并发（baostock 单会话但可容纳少量并发查询），避免全局互斥锁导致的线程退化

# baostock socket 读写超时（秒）：recv() 在服务端沉默时不再无限期阻塞，
# 避免工作线程持有信号量不释放、拖垮整个同步进程。
_BS_SOCKET_TIMEOUT = 30


def _apply_bs_socket_timeout() -> None:
    """为 baostock 默认会话 socket 设置读写超时，避免 recv() 无限期阻塞。

    baostock 在 login() 后将连接句柄存储于 baostock.common.context.default_socket，
    后续所有查询复用该 socket。在此设置超时后，recv() 在服务端长时间沉默时
    会抛出 socket.timeout，由上层统一作为会话失效处理并重新登录。
    """
    try:
        import baostock.common.context as _bs_ctx  # type: ignore

        sock = getattr(_bs_ctx, "default_socket", None)
        if sock is not None:
            sock.settimeout(_BS_SOCKET_TIMEOUT)
    except Exception as e:
        logger.warning(f"baostock socket 超时设置失败，后续查询可能无限期阻塞: {e}")


# ST 标记正则（与 trading_constraints.py 保持一致）
_ST_PATTERNS = re.compile(r"^(ST|\*ST|SST|N ST)", re.IGNORECASE)


def _cleanup_bs_on_exit() -> None:
    """进程退出时保证 baostock 会话被正确注销。"""
    global _bs, _HAS_BS, _bs_logged_in
    if _bs_logged_in and _bs is not None:
        try:
            _bs.logout()  # type: ignore
        except Exception as e:
            logger.debug(f"baostock logout 失败: {e}")
        _bs_logged_in = False
        _HAS_BS = False
        _bs = None
        logger.debug("baostock 会话已在进程退出时清理")


atexit.register(_cleanup_bs_on_exit)


class BaostockProvider(DataProvider):
    """baostock 数据源实现。"""

    name = "baostock"
    supports_kline = True
    supports_quote = False  # baostock 不提供实时行情，由腾讯 API 替代
    supports_metadata = True

    # ── 内部工具方法 ──────────────────────────────────────────

    def _ensure_import(self) -> None:
        global _bs, _HAS_BS
        if _HAS_BS:
            return
        try:
            import baostock as _bs_mod  # type: ignore

            _bs = _bs_mod
            _HAS_BS = True
        except ImportError:
            msg = "baostock 未安装，请运行: pip install baostock"
            raise RuntimeError(msg)

    def _ensure_login(self) -> None:
        global _bs_logged_in
        if not _HAS_BS:
            self._ensure_import()
        if _bs_logged_in:
            return
        # 注意：调用者必须已持有 _bs_semaphore
        # baostock login() 内部的 socket.connect() 与首次 recv() 均不设超时：
        # 服务端会话失效时 connect()/recv() 会无限期阻塞，持住信号量不释放，
        # 进而耗尽全部工作线程导致同步进程死锁。此处为新建 socket 设置默认超时，
        # 覆盖 connect() 与登录应答的 recv()；超时后重置登录态，下一只股票将重新登录。
        prev_timeout = socket.getdefaulttimeout()
        socket.setdefaulttimeout(_BS_SOCKET_TIMEOUT)
        try:
            lg = _bs.login()  # type: ignore
        except Exception as e:
            _bs_logged_in = False
            logger.warning(f"{self.name} baostock 登录异常: {str(e)[:200]}")
            raise
        finally:
            socket.setdefaulttimeout(prev_timeout)
        if lg.error_code != "0":
            msg = f"baostock 登录失败: {lg.error_msg}"
            raise RuntimeError(msg)
        _bs_logged_in = True
        _apply_bs_socket_timeout()
        logger.debug(f"✅ baostock 登录成功（{self.name} provider）")

    def _logout(self) -> None:
        global _bs_logged_in
        if _bs_logged_in and _bs is not None:
            try:
                _bs.logout()  # type: ignore
            except Exception as e:
                logger.debug(f"{self.name} baostock logout 异常: {e}")
            _bs_logged_in = False

    @staticmethod
    def _is_bs_session_error(error_code: str) -> bool:
        """判断错误码是否表示会话/网络失效，应重新登录后重试。"""
        return error_code in {
            "10001001",  # BSERR_NO_LOGIN 用户未登录
            "10002001",  # BSERR_SOCKET_ERR 网络错误
            "10002002",  # BSERR_CONNECT_FAIL 网络连接失败
            "10002003",  # BSERR_CONNECT_TIMEOUT 网络连接超时
            "10002004",  # BSERR_RECVCONNECTION_CLOSED 连接断开
            "10002005",  # BSERR_SENDSOCK_FAIL 发送失败
            "10002006",  # BSERR_SENDSOCK_TIMEOUT 发送超时
            "10002007",  # BSERR_RECVSOCK_FAIL 接收错误（含 socket 超时）
            "10002008",  # BSERR_RECVSOCK_TIMEOUT 接收超时
        }

    def _query_stock_basic(self, ticker: str) -> list[dict]:
        """查询股票基本信息。"""
        with _bs_semaphore:
            self._ensure_login()
            rs = _bs.query_stock_basic(code=ticker)  # type: ignore
        if rs.error_code != "0":
            logger.debug(f"{self.name} 基本查询失败 {ticker}: {rs.error_msg}")
            return []
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        return rows

    # ── 核心接口实现 ──────────────────────────────────────────

    def fetch_kline(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        frequency: str = "d",
        adjustflag: str = "1",
    ) -> KlineData | None:
        ticker = validate_ticker(ticker)
        start_date = validate_date(start_date)
        end_date = validate_date(end_date)

        self._ensure_import()

        rows: list[list[str]] = []
        try:
            with _bs_semaphore:
                # baostock 仅支持单会话：登录和查询必须在同一信号量下原子执行
                self._ensure_login()
                rs = _bs.query_history_k_data_plus(  # type: ignore
                    ticker,
                    "date,open,high,low,close,volume,amount",
                    start_date=start_date,
                    end_date=end_date,
                    frequency=frequency,
                    adjustflag=adjustflag,
                )
                if rs.error_code != "0":
                    # 会话失效或网络错误：注销后重新登录再重试
                    if self._is_bs_session_error(rs.error_code):
                        logger.warning(
                            f"{self.name} 会话/网络错误 [{rs.error_code}]，重新登录: {ticker}"
                        )
                        self._logout()
                        # 仅对服务端主动返回的未登录错误做立即重试（响应快）；
                        # 网络/接收类错误由上层重试入口按需重新登录，避免重复阻塞。
                        if rs.error_code == "10001001":  # BSERR_NO_LOGIN
                            self._ensure_login()
                            rs = _bs.query_history_k_data_plus(  # type: ignore
                                ticker,
                                "date,open,high,low,close,volume,amount",
                                start_date=start_date,
                                end_date=end_date,
                                frequency=frequency,
                                adjustflag=adjustflag,
                            )
                    if rs.error_code != "0":
                        logger.warning(f"{self.name} K 线查询失败 [{ticker}]: {rs.error_msg}")
                        return None
                    while rs.next():
                        rows.append(rs.get_row_data())
                    return self._build_kline_data(ticker, rows, rs.fields)
                while rs.next():
                    rows.append(rs.get_row_data())
        except Exception as e:
            # socket.timeout / OSError 等：会话可能已断开，重置登录状态，
            # 下一只股票将在 _ensure_login 中重新登录
            _bs_logged_in = False
            logger.warning(f"{self.name} K 线拉取异常 {ticker}: {str(e)[:200]}")
            return None

        if not rows:
            logger.debug(f"{self.name} 空数据: {ticker} {start_date}~{end_date}")
            return None

        return self._build_kline_data(ticker, rows, rs.fields)

    @staticmethod
    def _build_kline_data(
        ticker: str, rows: list[list[str]], fields: list[str]
    ) -> KlineData | None:
        """从查询结果构建 KlineData。

        停牌日 baostock 会返回空字符串，直接 ``fillna(0.0)`` 会把 OHLC 变成 0，
        这些假 0 价格会污染均线、涨跌幅与回测。这里改为剔除 OHLC 任一缺失的行；
        volume/amount 缺失按 0 处理（停牌日成交为 0 属正常语义）。
        """
        import pandas as pd

        df = pd.DataFrame(rows, columns=fields)
        for col in ("open", "high", "low", "close"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["open", "high", "low", "close"])
        if df.empty:
            return None
        return KlineData(
            timestamps=pd.to_datetime(df["date"]).tolist(),
            open=df["open"].astype(float).tolist(),
            high=df["high"].astype(float).tolist(),
            low=df["low"].astype(float).tolist(),
            close=df["close"].astype(float).tolist(),
            volume=pd.to_numeric(df["volume"], errors="coerce").fillna(0.0).tolist(),
            amount=pd.to_numeric(df["amount"], errors="coerce").fillna(0.0).tolist(),
        )

    def fetch_quote(self, ticker: str) -> RealtimeQuote | None:
        """Baostock 不提供实时行情，返回 None。"""
        return None

    def fetch_metadata(self, ticker: str) -> StockMetadata | None:
        ticker = validate_ticker(ticker)
        rows = self._query_stock_basic(ticker)
        if not rows:
            return None

        row = rows[0]
        # baostock stock_basic 字段顺序：
        # 0=code, 1=code_name, 2=ipoDate, 3=outDate, ...
        _ = row[0] if len(row) > 0 else ticker  # code: 保留用于调试日志
        name = row[1] if len(row) > 1 else ""
        ipo_date = row[2] if len(row) > 2 else None
        out_date = row[3] if len(row) > 3 else None

        is_st = bool(_ST_PATTERNS.match(name.strip())) if name else False

        return StockMetadata(
            ticker=ticker,
            ipo_date=ipo_date,
            out_date=out_date,
            is_st=is_st,
            source=self.name,
        )

    @cached(ttl=1800)
    def check_st_status(self, ticker: str) -> bool:
        """检查是否为 ST 标的（带 TTL 缓存，避免无限增长）。"""
        meta = self.fetch_metadata(ticker)
        return meta.is_st if meta else False

    def check_delisted(self, ticker: str) -> bool:
        """检查股票是否已退市。"""
        meta = self.fetch_metadata(ticker)
        if not meta or not meta.out_date:
            return False
        try:
            out_dt = datetime.strptime(meta.out_date, "%Y-%m-%d").date()
            return out_dt < datetime.now().date()
        except ValueError:
            return False

    def check_new_stock(
        self,
        ticker: str,
        eval_date: str,
        min_listing_days: int = 60,
    ) -> tuple[bool, str]:
        """检查是否为次新股。

        Returns
        -------
        (is_new_stock, reason)

        """
        meta = self.fetch_metadata(ticker)
        if not meta or not meta.ipo_date:
            return False, ""
        try:
            ipo_dt = datetime.strptime(meta.ipo_date, "%Y-%m-%d").date()
            eval_dt = datetime.strptime(eval_date, "%Y-%m-%d").date()
            calendar_days = (eval_dt - ipo_dt).days
            trading_days_approx = int(calendar_days * 0.7)
            if trading_days_approx < min_listing_days:
                return True, (
                    f"{ticker}: 次新股，上市约 {trading_days_approx} 个交易日"
                    f" (IPO: {meta.ipo_date})"
                )
        except ValueError:
            pass
        return False, ""

    def health_check(self) -> bool:
        """尝试拉取一只已知股票的基本信息。"""
        try:
            meta = self.fetch_metadata("sh.600519")
            return meta is not None
        except Exception as e:
            logger.debug(f"{self.name} health check 异常: {e}")
            return False
