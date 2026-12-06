"""测试飞书通知模块（trade_krono_cli.notify.feishu）— 基于 feishu_utils 直接调用。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch


class TestSendFeishu:
    """send_feishu 基础功能测试。"""

    def _make_result(self, returncode: int) -> SimpleNamespace:
        return SimpleNamespace(returncode=returncode, stdout="", stderr="")

    def test_text_mode_sends(self) -> None:
        """text 模式应构建文本卡片并发送。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with (
            patch("scripts.feishu_utils.get_webhook_url", return_value="https://hook.test"),
            patch("scripts.feishu_utils.build_text_card") as mock_build,
            patch("scripts.feishu_utils.send_feishu", return_value=True) as mock_send,
        ):
            mock_build.return_value = {"msg_type": "interactive", "card": {}}
            result = send_feishu("hello world", webhook_url="https://hook.test")
            assert result is True
            mock_build.assert_called_once()
            assert "hello world" in mock_build.call_args[0][0]
            mock_send.assert_called_once()

    def test_ci_mode_sends(self) -> None:
        """ci 模式应构建 CI 卡片并发送。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with (
            patch("scripts.feishu_utils.get_webhook_url", return_value="https://hook.test"),
            patch("scripts.feishu_utils.build_ci_card") as mock_build,
            patch("scripts.feishu_utils.send_feishu", return_value=True),
        ):
            mock_build.return_value = {"msg_type": "interactive", "card": {}}
            result = send_feishu(
                "",
                mode="ci",
                webhook_url="https://hook.test",
                status="success",
                branch="master",
                commit="abc123",
                jobs="lint✅",
                run_url="https://ci.test/1",
            )
            assert result is True
            _, kwargs = mock_build.call_args
            assert kwargs["status"] == "success"
            assert kwargs["branch"] == "master"
            assert kwargs["commit"] == "abc123"

    def test_daily_mode_sends(self) -> None:
        """daily 模式应构建 daily 卡片并发送。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with (
            patch("scripts.feishu_utils.get_webhook_url", return_value="https://hook.test"),
            patch("scripts.feishu_utils.build_daily_card") as mock_build,
            patch("scripts.feishu_utils.send_feishu", return_value=True),
        ):
            mock_build.return_value = {"msg_type": "interactive", "card": {}}
            result = send_feishu(
                "",
                mode="daily",
                webhook_url="https://hook.test",
                status="success",
                date="2026-09-04",
                tickers="600519",
                top3="600519:BUY",
                run_url="https://ci.test/1",
            )
            assert result is True
            _, kwargs = mock_build.call_args
            assert kwargs["date"] == "2026-09-04"
            assert kwargs["tickers"] == "600519"

    def test_buffett_mode_sends(self) -> None:
        """buffett 模式应构建巴菲特卡片并发送。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with (
            patch("scripts.feishu_utils.get_webhook_url", return_value="https://hook.test"),
            patch("scripts.feishu_utils.build_buffett_card") as mock_build,
            patch("scripts.feishu_utils.send_feishu", return_value=True),
        ):
            mock_build.return_value = {"msg_type": "interactive", "card": {}}
            result = send_feishu(
                "",
                mode="buffett",
                webhook_url="https://hook.test",
                result_file="outputs/results/buffett.txt",
            )
            assert result is True
            mock_build.assert_called_once_with("outputs/results/buffett.txt")

    def test_missing_result_file_for_buffett_returns_false(self) -> None:
        """buffett 模式缺少 result_file 应返回 False。"""
        from trade_krono_cli.notify.feishu import send_feishu

        result = send_feishu("", mode="buffett")
        assert result is False

    def test_unknown_mode_returns_false(self) -> None:
        """未知模式应返回 False。"""
        from trade_krono_cli.notify.feishu import send_feishu

        result = send_feishu("msg", mode="weird")  # type: ignore[arg-type]
        assert result is False

    def test_exception_returns_false(self) -> None:
        """配置加载失败等异常应返回 False。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with patch(
            "scripts.feishu_utils.load_config", side_effect=FileNotFoundError("no config")
        ):
            result = send_feishu("msg")
            assert result is False

    def test_channel_passed_to_get_webhook_url(self) -> None:
        """channel 参数应传递给 get_webhook_url。"""
        from trade_krono_cli.notify.feishu import send_feishu

        with (
            patch("scripts.feishu_utils.get_webhook_url", return_value="https://hook.test") as mock_url,
            patch("scripts.feishu_utils.build_text_card", return_value={"msg_type": "text", "text": "x"}),
            patch("scripts.feishu_utils.send_feishu", return_value=True),
        ):
            send_feishu("msg", channel="alerts", webhook_url="https://hook.test")
            mock_url.assert_called_once()
            assert mock_url.call_args[0][1] == "alerts"
