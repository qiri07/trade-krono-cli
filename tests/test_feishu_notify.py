"""测试飞书推送统一库（scripts.feishu_utils / scripts.feishu_cli）。

原 scripts.feishu_notify / scripts.feishu_core 为向后兼容重导出层，已删除；
全部功能已下沉至 scripts.feishu_utils，CLI 入口为 scripts.feishu_cli。
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).parent.parent


class TestReadTop3FromResults:
    """_read_top3_from_results 测试（实际定义在 scripts.feishu_cli）。"""

    def test_file_not_exists(self, tmp_path: Path) -> None:
        """文件不存在时返回默认文本。"""
        with patch("scripts.feishu_cli.Path") as mock_path:
            mock_path.return_value.exists.return_value = False
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert result == "（无报告生成）"

    def test_invalid_json(self, tmp_path: Path) -> None:
        """JSON 解析失败时返回错误提示。"""
        results_file = tmp_path / "results.json"
        results_file.write_text("{invalid", encoding="utf-8")
        with patch("scripts.feishu_cli.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = "{invalid"
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert "解析结果文件失败" in result

    def test_empty_results_dict(self, tmp_path: Path) -> None:
        """结果为空 dict 时返回默认文本。"""
        results_file = tmp_path / "results.json"
        results_file.write_text(json.dumps({}), encoding="utf-8")
        with patch("scripts.feishu_cli.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = "{}"
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert "无推荐结果" in result

    def test_empty_results_list(self, tmp_path: Path) -> None:
        """结果为空列表时返回默认文本。"""
        results_file = tmp_path / "results.json"
        results_file.write_text("[]", encoding="utf-8")
        with patch("scripts.feishu_cli.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = "[]"
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert "无推荐结果" in result

    def test_valid_results(self, tmp_path: Path) -> None:
        """有效结果时返回正确格式的字符串。"""
        results_file = tmp_path / "results.json"
        data = {
            "project": "trade-krono-cli",
            "results": [
                {"ticker": "sh.600519", "ta_signal": "BUY", "ranking_score": 0.85},
                {"ticker": "sz.000858", "ta_signal": "HOLD", "ranking_score": 0.72},
            ],
        }
        results_file.write_text(json.dumps(data), encoding="utf-8")
        with patch("scripts.feishu_cli.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = json.dumps(data)
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert "600519" in result
            assert "BUY" in result
            assert "0.85" in result

    def test_unknown_format_returns_default(self, tmp_path: Path) -> None:
        """非 dict 非 list 的格式返回未知格式提示。"""
        results_file = tmp_path / "results.json"
        results_file.write_text('"just a string"', encoding="utf-8")
        with patch("scripts.feishu_cli.Path") as mock_path_cls:
            mock_path = mock_path_cls.return_value
            mock_path.exists.return_value = True
            mock_path.read_text.return_value = '"just a string"'
            from scripts.feishu_cli import _read_top3_from_results

            result = _read_top3_from_results()
            assert "未知结果格式" in result


class TestFeishuUtilsSymbols:
    """feishu_utils 公共符号可导入（原 feishu_notify 重导出层已废弃）。"""

    def test_card_builders_exist(self) -> None:
        """卡片构建函数均在 feishu_utils 中。"""
        import scripts.feishu_utils as fu

        for name in ("build_ci_card", "build_buffett_card", "build_daily_card", "build_text_card"):
            assert hasattr(fu, name)

    def test_push_and_send_exist(self) -> None:
        """推送入口均在 feishu_utils 中。"""
        import scripts.feishu_utils as fu

        for name in ("push_feishu", "send_feishu", "send_notification", "load_config", "get_webhook_url"):
            assert hasattr(fu, name)
