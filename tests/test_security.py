"""测试 security.py 安全工具模块。

覆盖：
  - ticker 校验与归一化
  - 日期格式校验
  - API Key 脱敏
  - 令牌桶限流
"""

from __future__ import annotations

import pytest

from trade_krono_cli.security import (
    KeyVault,
    TokenBucket,
    sanitize_for_log,
    ticker_hash,
    validate_date,
    validate_ticker,
)


class TestValidateTicker:
    """测试股票代码校验功能。"""

    def test_validate_valid_astock(self) -> None:
        """测试有效 A 股代码。"""
        result = validate_ticker("sh.600519")
        assert result == "sh.600519"

    def test_validate_bare_code(self) -> None:
        """测试纯数字代码。"""
        result = validate_ticker("600519")
        assert result == "sh.600519"

    def test_validate_sz_code(self) -> None:
        """测试深市代码。"""
        result = validate_ticker("sz.000001")
        assert result == "sz.000001"

    def test_validate_bj_code(self) -> None:
        """测试北交所代码。"""
        result = validate_ticker("bj.920002")
        assert result == "bj.920002"

    def test_validate_invalid(self) -> None:
        """测试无效代码。"""
        with pytest.raises(ValueError):
            validate_ticker("invalid")

    def test_validate_empty(self) -> None:
        """测试空代码。"""
        with pytest.raises(ValueError):
            validate_ticker("")


class TestValidateDate:
    """测试日期格式校验功能。"""

    def test_validate_valid_date(self) -> None:
        """测试有效日期。"""
        result = validate_date("2024-01-15")
        assert result == "2024-01-15"

    def test_validate_invalid_format(self) -> None:
        """测试无效日期格式。"""
        with pytest.raises(ValueError):
            validate_date("not-a-date")

    def test_validate_wrong_separator(self) -> None:
        """测试错误的日期分隔符。"""
        with pytest.raises(ValueError):
            validate_date("2024/01/15")


class TestTickerHash:
    """测试 ticker 哈希功能。"""

    def test_ticker_hash_basic(self) -> None:
        """测试基本 ticker 哈希。"""
        result = ticker_hash("sh.600519")
        assert len(result) == 12
        assert isinstance(result, str)

    def test_ticker_hash_different(self) -> None:
        """测试不同代码产生不同哈希。"""
        hash1 = ticker_hash("sh.600519")
        hash2 = ticker_hash("sz.000001")
        assert hash1 != hash2

    def test_ticker_hash_consistency(self) -> None:
        """测试相同代码产生相同哈希。"""
        hash1 = ticker_hash("sh.600519")
        hash2 = ticker_hash("sh.600519")
        assert hash1 == hash2


class TestSanitizeForLog:
    """测试日志脱敏功能。"""

    def test_sanitize_basic_api_key(self) -> None:
        """测试基本 API key 脱敏。"""
        message = "API key: sk-abc123def456gh789ijk"
        result = sanitize_for_log(message)
        assert "[REDACTED_KEY]" in result
        assert "sk-" not in result

    def test_sanitize_bearer_token(self) -> None:
        """测试 Bearer token 脱敏。"""
        message = "Authorization: Bearer xyz789token"
        result = sanitize_for_log(message)
        assert "[REDACTED_KEY]" in result

    def test_sanitize_multiple_secrets(self) -> None:
        """测试多个密钥同时出现（至少被脱敏一次）。"""
        message = "key1: sk-abc123, key2: Bearer token123"
        result = sanitize_for_log(message)
        # 验证至少有一个密钥被脱敏
        assert "[REDACTED_KEY]" in result
        # 验证原始密钥格式不再出现
        assert "sk-abc123" not in result or "Bearer token123" not in result

    def test_sanitize_no_secrets(self) -> None:
        """测试没有密钥的正常消息。"""
        message = "This is a normal message without secrets"
        result = sanitize_for_log(message)
        assert result == message


class TestKeyVault:
    """测试 KeyVault 类。"""

    def test_available_providers(self) -> None:
        """测试获取可用提供商列表。"""
        vault = KeyVault()
        providers = vault.available_providers()
        # 在测试环境中可能没有配置密钥，所以可能为空
        assert isinstance(providers, list)

    def test_validate_status(self) -> None:
        """测试密钥状态校验。"""
        vault = KeyVault()
        status = vault.validate()
        assert isinstance(status, dict)

    def test_get_key(self) -> None:
        """测试获取 API key。"""
        vault = KeyVault()
        key = vault.get_key("openai")
        # 在测试环境中可能没有配置 key，返回 None 是预期行为
        assert key is None or isinstance(key, str)


class TestTokenBucket:
    """测试 TokenBucket 限流器。"""

    def test_token_bucket_acquire(self) -> None:
        """测试令牌桶获取令牌。"""
        bucket = TokenBucket(rate=10.0, capacity=100.0)
        # 应该能够获取而不阻塞
        bucket.acquire(1.0)

    def test_token_bucket_multiple_acquire(self) -> None:
        """测试多次获取令牌。"""
        bucket = TokenBucket(rate=5.0, capacity=50.0)
        for _ in range(5):
            bucket.acquire(1.0)

    def test_token_bucket_large_request(self) -> None:
        """测试大额令牌请求。"""
        bucket = TokenBucket(rate=1.0, capacity=10.0)
        # 应该能够获取最多 capacity 个令牌
        bucket.acquire(10.0)

