"""测试 bs_session — baostock 会话管理模块。"""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest

from trade_krono_cli import bs_session


class TestGetLimiter:
    """TokenBucket 限流器获取测试。"""

    def test_creates_limiter(self, monkeypatch) -> None:
        from trade_krono_cli.bs_session import _get_limiter

        settings = MagicMock()
        settings.baostock_sleep_sec = 0.5
        limiter = _get_limiter(settings)
        assert limiter is not None

    def test_reuses_existing(self, monkeypatch) -> None:
        from trade_krono_cli.bs_session import _get_limiter

        settings = MagicMock()
        settings.baostock_sleep_sec = 1.0
        # 首次创建
        l1 = _get_limiter(settings)
        # 再次调用应返回同一个实例（模块级缓存）
        l2 = _get_limiter(settings)
        assert l1 is l2


class TestClearBaostockGlobals:
    """clear_baostock_globals 重置测试。"""

    def test_resets_all_globals(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        # 设置状态
        bs_session._bs = MagicMock()
        bs_session._HAS_BS = True
        bs_session._bs_logged_in = True
        bs_session._bs_limiter = MagicMock()
        bs_session._bs_login_lock = threading.Lock()

        bs_session.clear_baostock_globals()

        assert bs_session._bs is None
        assert bs_session._HAS_BS is False
        assert bs_session._bs_logged_in is False
        assert bs_session._bs_limiter is None

    def test_idempotent(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        bs_session.clear_baostock_globals()
        bs_session.clear_baostock_globals()  # 重复调用不应报错


class TestEnsureBsImport:
    """_ensure_bs_import 测试。"""

    def test_success(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        monkeypatch.setattr(bs_session, "_bs", None)
        monkeypatch.setattr(bs_session, "_HAS_BS", False)

        with patch.dict("sys.modules", {"baostock": mock_bs}):
            bs_session._ensure_bs_import()
            assert bs_session._HAS_BS is True
            assert bs_session._bs is mock_bs

    def test_already_imported(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)

        with patch.dict("sys.modules", {"baostock": mock_bs}):
            bs_session._ensure_bs_import()
            # 应已导入，不再重新导入
            assert bs_session._HAS_BS is True

    def test_import_error(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        monkeypatch.setattr(bs_session, "_bs", None)
        monkeypatch.setattr(bs_session, "_HAS_BS", False)

        with (
            patch("builtins.__import__", side_effect=ImportError("no baostock")),
            pytest.raises(RuntimeError, match="baostock 未安装"),
        ):
            bs_session._ensure_bs_import()


class TestEnsureBsLogin:
    """_ensure_bs_login 双重检查锁定测试。"""

    def test_success(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        mock_login_result = MagicMock()
        mock_login_result.error_code = "0"
        mock_login_result.error_msg = ""
        mock_bs.login.return_value = mock_login_result

        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", False)

        bs_session._ensure_bs_login()
        assert bs_session._bs_logged_in is True
        mock_bs.login.assert_called_once()

    def test_already_logged_in(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", True)

        bs_session._ensure_bs_login()
        # 已登录，不应再调用 login
        mock_bs.login.assert_not_called()

    def test_login_failure(self, monkeypatch) -> None:
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        mock_login_result = MagicMock()
        mock_login_result.error_code = "10001001"
        mock_login_result.error_msg = "用户未登录"
        mock_bs.login.return_value = mock_login_result

        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", False)

        with pytest.raises(RuntimeError, match="baostock 登录失败"):
            bs_session._ensure_bs_login()

    def test_concurrent_login(self, monkeypatch) -> None:
        """多线程并发登录：只应调用一次 login。"""
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        mock_login_result = MagicMock()
        mock_login_result.error_code = "0"
        mock_login_result.error_msg = ""
        mock_bs.login.return_value = mock_login_result

        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", False)

        errors: list[Exception] = []

        def worker() -> None:
            try:
                bs_session._ensure_bs_login()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert bs_session._bs_logged_in is True
        # 双重检查锁定确保 login 只被调用一次
        assert mock_bs.login.call_count == 1


class _FakeRecordSet:
    """模拟 baostock 返回的 RecordSet。"""

    def __init__(self, error_code: str, error_msg: str, rows: list[list[str]]) -> None:
        self.error_code = error_code
        self.error_msg = error_msg
        self._rows = rows
        self._idx = 0

    def next(self) -> bool:
        if self._idx < len(self._rows):
            self._idx += 1
            return True
        return False

    def get_row_data(self) -> list[str]:
        return self._rows[self._idx - 1]


class TestQueryStockIndustry:
    """query_stock_industry：行业代码查询（证监会 J 类行业）。"""

    def _mock_bs_success(self, monkeypatch, rows: list[list[str]]) -> None:
        mock_bs = MagicMock()
        mock_bs.query_stock_industry.return_value = _FakeRecordSet("0", "", rows)
        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", True)

    def test_returns_industry_code_index_3(self, monkeypatch) -> None:
        """行数据索引 3 为行业代码（如 J66货币金融服务）。"""
        from trade_krono_cli import bs_session

        self._mock_bs_success(
            monkeypatch,
            [["2026-12-03", "sh.600036", "中国银行", "J66货币金融服务", "证监会行业分类"]],
        )
        code = bs_session.query_stock_industry("sh.600036")
        assert code == "J66货币金融服务"

    def test_error_code_nonzero_returns_none(self, monkeypatch) -> None:
        """baostock 返回错误码时返回 None。"""
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        mock_bs.query_stock_industry.return_value = _FakeRecordSet("10001", "查询失败", [])
        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", True)

        assert bs_session.query_stock_industry("sh.600036") is None

    def test_empty_rows_returns_none(self, monkeypatch) -> None:
        """无行数据时返回 None。"""
        from trade_krono_cli import bs_session

        self._mock_bs_success(monkeypatch, [])
        assert bs_session.query_stock_industry("sh.600036") is None

    def test_short_row_returns_none(self, monkeypatch) -> None:
        """行长度不足 4 列时返回 None（避免越界）。"""
        from trade_krono_cli import bs_session

        self._mock_bs_success(monkeypatch, [["2026-12-03", "sh.600036"]])
        assert bs_session.query_stock_industry("sh.600036") is None

    def test_exception_returns_none(self, monkeypatch) -> None:
        """查询抛异常时返回 None，不向上抛出。"""
        from trade_krono_cli import bs_session

        mock_bs = MagicMock()
        mock_bs.query_stock_industry.side_effect = RuntimeError("network down")
        monkeypatch.setattr(bs_session, "_bs", mock_bs)
        monkeypatch.setattr(bs_session, "_HAS_BS", True)
        monkeypatch.setattr(bs_session, "_bs_logged_in", True)

        assert bs_session.query_stock_industry("sh.600036") is None
