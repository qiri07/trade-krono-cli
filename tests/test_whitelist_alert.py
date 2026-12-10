"""测试 whitelist_alert 行业分流逻辑。

覆盖：
- _is_financial_industry：证监会 J 类行业代码判定
- _load_financial：从 financial_cache 读取并返回 (fin, industry)
- _write_industry_to_cache：仅在已有记录时更新，不插入空壳行
- _get_industry_code：进程缓存命中优先，缺失则调 baostock 并回写
- analyze_whitelist：金融股跳过资产负债率检查，非金融股受约束
"""
from __future__ import annotations

import json
import sqlite3
import time

import pytest


def _make_conn(tmp_path, rows, created=None):
    """创建带数据的临时 financial_cache 数据库。"""
    if created is None:
        created = time.time()
    db_path = tmp_path / "pipeline_cache.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE financial_cache ("
        "ticker TEXT, date TEXT, ttl REAL, data BLOB, created REAL, "
        "PRIMARY KEY (ticker, date))"
    )
    for ticker, date, data_dict in rows:
        conn.execute(
            "INSERT INTO financial_cache (ticker, date, ttl, data, created) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                ticker,
                date,
                7776000.0,
                json.dumps(data_dict, ensure_ascii=False).encode(),
                created,
            ),
        )
    conn.commit()
    conn.close()
    return db_path


def _patch_db(monkeypatch, whitelist_alert, db_path):
    """将 whitelist_alert 的数据库访问指向临时数据库。

    _load_financial 位于 financial 子模块，_write_industry_to_cache 位于
    industry 子模块，两者均从 scripts._utils 导入 get_cache_db_path /
    get_sqlite_conn，故需分别打补丁。
    """
    monkeypatch.setattr(
        whitelist_alert.financial, "get_cache_db_path", lambda: db_path
    )
    monkeypatch.setattr(
        whitelist_alert.financial, "get_sqlite_conn", sqlite3.connect
    )
    monkeypatch.setattr(
        whitelist_alert.industry, "get_cache_db_path", lambda: db_path
    )
    monkeypatch.setattr(
        whitelist_alert.industry, "get_sqlite_conn", sqlite3.connect
    )


class TestIsFinancialIndustry:
    """_is_financial_industry：证监会 J 类行业代码判定。"""

    @pytest.mark.parametrize(
        "code,expected",
        [
            ("J66货币金融服务", True),
            ("J67资本市场服务", True),
            ("J68保险业", True),
            ("J69其他金融业", True),
            ("J66", True),
            ("J67", True),
            ("J68", True),
            ("J69", True),
            ("I66信息传输", False),
            ("C30化学原料", False),
            ("", False),
            (None, False),
        ],
    )
    def test_industry_classification(self, code, expected):
        from scripts.whitelist_alert import _is_financial_industry

        assert _is_financial_industry(code) is expected


class TestLoadFinancialWithIndustry:
    """_load_financial：从 financial_cache 读取并返回 (fin, industry)。"""

    def test_returns_industry_from_cache(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = _make_conn(
            tmp_path,
            [
                (
                    "sh.600036",
                    "2026-12-03",
                    {
                        "pe_ttm": 6.9,
                        "pb": 0.9,
                        "debt_to_asset": 89.9,
                        "industry": "J66货币金融服务",
                    },
                )
            ],
        )
        _patch_db(monkeypatch, whitelist_alert, db_path)

        fin, industry = whitelist_alert._load_financial("sh.600036")
        assert fin["debt_to_asset"] == 89.9
        assert industry == "J66货币金融服务"

    def test_expired_cache_still_returns_industry(self, tmp_path, monkeypatch):
        """财务缓存已过期时，fin 为空但 industry 仍应被返回（避免重复调 baostock）。"""
        from scripts import whitelist_alert

        db_path = _make_conn(
            tmp_path,
            [
                (
                    "sh.600036",
                    "2026-12-03",
                    {
                        "pe_ttm": 6.9,
                        "pb": 0.9,
                        "debt_to_asset": 89.9,
                        "industry": "J66货币金融服务",
                    },
                )
            ],
            created=time.time() - 100 * 86400,  # 100天前，已超过 90 天 TTL
        )
        _patch_db(monkeypatch, whitelist_alert, db_path)

        fin, industry = whitelist_alert._load_financial("sh.600036")
        assert fin == {}  # 财务指标已过期，返回空
        assert industry == "J66货币金融服务"  # 但行业代码仍应返回

    def test_returns_none_industry_when_missing(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = _make_conn(
            tmp_path,
            [
                (
                    "sh.600036",
                    "2026-12-03",
                    {"pe_ttm": 6.9, "pb": 0.9, "debt_to_asset": 89.9},
                )
            ],
        )
        _patch_db(monkeypatch, whitelist_alert, db_path)

        fin, industry = whitelist_alert._load_financial("sh.600036")
        assert industry is None
        assert fin["debt_to_asset"] == 89.9

    def test_empty_cache_returns_empty(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = tmp_path / "empty.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE financial_cache ("
            "ticker TEXT, date TEXT, ttl REAL, data BLOB, created REAL, "
            "PRIMARY KEY (ticker, date))"
        )
        conn.commit()
        conn.close()
        _patch_db(monkeypatch, whitelist_alert, db_path)

        fin, industry = whitelist_alert._load_financial("sh.600036")
        assert fin == {}
        assert industry is None


class TestWriteIndustryToCache:
    """_write_industry_to_cache：仅在已有记录时更新，不插入空壳行。"""

    def _setup_db(self, tmp_path, existing_rows=None):
        db_path = tmp_path / "pipeline_cache.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE financial_cache ("
            "ticker TEXT, date TEXT, ttl REAL, data BLOB, created REAL, "
            "PRIMARY KEY (ticker, date))"
        )
        if existing_rows:
            for ticker, date, data_dict in existing_rows:
                conn.execute(
                    "INSERT INTO financial_cache (ticker, date, ttl, data, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        ticker,
                        date,
                        7776000.0,
                        json.dumps(data_dict, ensure_ascii=False).encode(),
                        time.time(),
                    ),
                )
        conn.commit()
        conn.close()
        return db_path

    def test_updates_existing_record(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = self._setup_db(
            tmp_path,
            [("sh.600036", "2026-12-03", {"pe_ttm": 6.9, "pb": 0.9})],
        )
        _patch_db(monkeypatch, whitelist_alert, db_path)

        whitelist_alert._write_industry_to_cache("sh.600036", "J66货币金融服务")

        conn = sqlite3.connect(str(db_path))
        row = conn.execute(
            "SELECT data FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            ("sh.600036",),
        ).fetchone()
        conn.close()
        payload = json.loads(row[0])
        assert payload["industry"] == "J66货币金融服务"
        assert payload["pe_ttm"] == 6.9  # 原有财务字段保留

    def test_no_insert_when_no_existing_record(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = self._setup_db(tmp_path, None)
        _patch_db(monkeypatch, whitelist_alert, db_path)

        whitelist_alert._write_industry_to_cache("sh.600036", "J66货币金融服务")

        conn = sqlite3.connect(str(db_path))
        count = conn.execute(
            "SELECT COUNT(*) FROM financial_cache WHERE ticker=?",
            ("sh.600036",),
        ).fetchone()[0]
        conn.close()
        assert count == 0


class TestGetIndustryCode:
    """_get_industry_code：进程缓存命中优先，缺失则调 baostock 并回写。"""

    def test_process_cache_hit_skips_baostock(self, monkeypatch):
        from scripts import whitelist_alert

        whitelist_alert._industry_cache.clear()
        whitelist_alert._industry_cache["sh.600036"] = "J66货币金融服务"

        baostock_called = False

        def fake_query(code):
            nonlocal baostock_called
            baostock_called = True
            return "J99不应该被调用"

        monkeypatch.setattr(
            whitelist_alert.industry, "query_stock_industry", fake_query
        )

        code = whitelist_alert._get_industry_code("sh.600036")
        assert code == "J66货币金融服务"
        assert baostock_called is False

    def test_process_cache_miss_calls_baostock_and_writes(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = tmp_path / "pipeline_cache.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE financial_cache ("
            "ticker TEXT, date TEXT, ttl REAL, data BLOB, created REAL, "
            "PRIMARY KEY (ticker, date))"
        )
        conn.execute(
            "INSERT INTO financial_cache (ticker, date, ttl, data, created) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "sh.600036",
                "2026-12-03",
                7776000.0,
                json.dumps({"pe_ttm": 6.9}, ensure_ascii=False).encode(),
                time.time(),
            ),
        )
        conn.commit()
        conn.close()

        _patch_db(monkeypatch, whitelist_alert, db_path)
        monkeypatch.setattr(
            whitelist_alert.industry,
            "query_stock_industry",
            lambda code: "J67资本市场服务",
        )
        whitelist_alert._industry_cache.clear()

        code = whitelist_alert._get_industry_code("sh.600036")
        assert code == "J67资本市场服务"

        # 验证已回写到缓存
        conn = sqlite3.connect(str(db_path))
        row = conn.execute(
            "SELECT data FROM financial_cache WHERE ticker=? ORDER BY date DESC LIMIT 1",
            ("sh.600036",),
        ).fetchone()
        conn.close()
        payload = json.loads(row[0])
        assert payload["industry"] == "J67资本市场服务"
        assert payload["pe_ttm"] == 6.9

    def test_baostock_failure_returns_none(self, tmp_path, monkeypatch):
        from scripts import whitelist_alert

        db_path = tmp_path / "pipeline_cache.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE financial_cache ("
            "ticker TEXT, date TEXT, ttl REAL, data BLOB, created REAL, "
            "PRIMARY KEY (ticker, date))"
        )
        conn.commit()
        conn.close()

        _patch_db(monkeypatch, whitelist_alert, db_path)
        monkeypatch.setattr(
            whitelist_alert.industry, "query_stock_industry", lambda code: None
        )
        whitelist_alert._industry_cache.clear()

        code = whitelist_alert._get_industry_code("sh.600036")
        assert code is None


class TestAnalyzeWhitelistFinancialSkip:
    """analyze_whitelist：金融股跳过资产负债率检查，非金融股受约束。"""

    def _setup_analyze_env(self, monkeypatch, tmp_path):
        """设置 analyze_whitelist 所需的 mock 环境。"""
        db_path = _make_conn(
            tmp_path,
            [
                (
                    "sh.600036",
                    "2026-12-03",
                    {
                        "pe_ttm": 6.9,
                        "pb": 0.9,
                        "debt_to_asset": 90.0,
                        "industry": "J66货币金融服务",
                    },
                ),
                (
                    "sz.000858",
                    "2026-12-03",
                    {
                        "pe_ttm": 15.0,
                        "pb": 2.0,
                        "debt_to_asset": 90.0,
                        "industry": "C30化学原料",
                    },
                ),
            ],
        )

        import scripts.whitelist_alert as wa

        # 将财务数据库访问重定向到临时数据库（_load_financial 位于 financial 子模块）。
        monkeypatch.setattr(wa.financial, "get_cache_db_path", lambda: db_path)
        monkeypatch.setattr(wa.financial, "get_sqlite_conn", sqlite3.connect)
        # analyze_whitelist 位于 orchestrator 子模块，其引用的外部名称
        # 绑定在 orchestrator 的命名空间中，故需打补丁到 wa.orchestrator。
        monkeypatch.setattr(wa.orchestrator, "_load_env", lambda: None)
        monkeypatch.setattr(
            wa.orchestrator, "_get_merged_whitelist", lambda: "sh.600036,sz.000858"
        )
        monkeypatch.setattr(wa.orchestrator, "market_key", lambda t: "a")
        monkeypatch.setattr(wa.orchestrator, "load_metadata_index", lambda: {})
        monkeypatch.setattr(wa.orchestrator, "_get_name", lambda t: "")
        monkeypatch.setattr(wa.orchestrator, "_check_cash_flow", lambda code: None)
        monkeypatch.setattr(
            wa.orchestrator,
            "_check_price_and_kline",
            lambda ticker, date_str=None: (None, None, False, False, False, False),
        )
        monkeypatch.setattr(
            wa.orchestrator, "_check_liquidity_and_market_cap", lambda ticker: (None, None)
        )
        wa._industry_cache.clear()

    def test_financial_stock_skips_debt_check(self, monkeypatch, tmp_path):
        """金融股负债率 90% 不应触发资产负债率告警。"""
        from scripts import whitelist_alert

        self._setup_analyze_env(monkeypatch, tmp_path)

        results = whitelist_alert.analyze_whitelist(
            tickers_str="sh.600036,sz.000858", check_cash_flow=False
        )

        alert_600036 = results.get("sh.600036")
        assert alert_600036 is not None
        # 金融股：负债率 90% 但不应告警（被跳过）
        debt_alerts = [a for a in alert_600036.alerts if "资产负债率" in a]
        assert len(debt_alerts) == 0, f"金融股不应触发资产负债率告警，实际：{alert_600036.alerts}"
        assert alert_600036.is_financial is True

    def test_non_financial_stock_triggers_debt_check(self, monkeypatch, tmp_path):
        """非金融股负债率 90% 应触发资产负债率告警。"""
        from scripts import whitelist_alert

        self._setup_analyze_env(monkeypatch, tmp_path)

        results = whitelist_alert.analyze_whitelist(
            tickers_str="sh.600036,sz.000858", check_cash_flow=False
        )

        alert_000858 = results.get("sz.000858")
        assert alert_000858 is not None
        # 非金融股：负债率 90% 应告警
        debt_alerts = [a for a in alert_000858.alerts if "资产负债率" in a]
        assert len(debt_alerts) == 1, f"非金融股应触发资产负债率告警，实际：{alert_000858.alerts}"
        assert alert_000858.is_financial is False
