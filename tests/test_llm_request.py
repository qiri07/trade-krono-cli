"""测试 llm_request.py LLM 调用追踪模块。

覆盖：
  - LLMRequest 数据模型
  - 哈希函数 (sha256_hex, hash_system_prompt, hash_user_prompt_structural)
  - to_dict 方法
  - frozen dataclass 不可变性
"""

from __future__ import annotations

import pytest

from trade_krono_cli.llm_request import (
    LLMRequest,
    hash_system_prompt,
    hash_user_prompt_structural,
    sha256_hex,
)


class TestSha256Hex:
    """测试 SHA-256 哈希工具函数。"""

    def test_sha256_hex_basic(self) -> None:
        """测试基本 SHA-256 哈希计算。"""
        result = sha256_hex("test string")
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)

    def test_sha256_hex_different_inputs(self) -> None:
        """测试不同输入产生不同哈希值。"""
        result1 = sha256_hex("hello")
        result2 = sha256_hex("world")
        assert result1 != result2

    def test_sha256_hex_consistency(self) -> None:
        """测试相同输入产生相同哈希值（确定性）。"""
        result1 = sha256_hex("consistent input")
        result2 = sha256_hex("consistent input")
        assert result1 == result2


class TestHashSystemPrompt:
    """测试系统提示词哈希函数。"""

    def test_hash_system_prompt_basic(self) -> None:
        """测试基本系统提示词哈希。"""
        prompt = "You are a helpful assistant."
        result = hash_system_prompt(prompt)
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)

    def test_hash_system_prompt_different(self) -> None:
        """测试不同提示词产生不同哈希值。"""
        prompt1 = "Be helpful."
        prompt2 = "Be informative."
        hash1 = hash_system_prompt(prompt1)
        hash2 = hash_system_prompt(prompt2)
        assert hash1 != hash2

    def test_hash_system_prompt_empty(self) -> None:
        """测试空提示词哈希。"""
        result = hash_system_prompt("")
        assert len(result) == 64


class TestHashUserPromptStructural:
    """测试用户提示词结构哈希函数。"""

    def test_hash_user_prompt_structural_basic(self) -> None:
        """测试基本用户提示词结构哈希。"""
        ticker = "sh.600519"
        date = "2024-01-15"
        analysts = ["analyst1", "analyst2"]
        result = hash_user_prompt_structural(ticker, date, analysts)
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)

    def test_hash_user_prompt_structural_different_tickers(self) -> None:
        """测试不同代码产生不同哈希值。"""
        ticker1 = "sh.600519"
        ticker2 = "sz.000001"
        date = "2024-01-15"
        analysts = ["analyst1"]
        hash1 = hash_user_prompt_structural(ticker1, date, analysts)
        hash2 = hash_user_prompt_structural(ticker2, date, analysts)
        assert hash1 != hash2

    def test_hash_user_prompt_structural_different_dates(self) -> None:
        """测试不同日期产生不同哈希值。"""
        ticker = "sh.600519"
        date1 = "2024-01-15"
        date2 = "2024-01-16"
        analysts = ["analyst1"]
        hash1 = hash_user_prompt_structural(ticker, date1, analysts)
        hash2 = hash_user_prompt_structural(ticker, date2, analysts)
        assert hash1 != hash2

    def test_hash_user_prompt_structural_with_kwargs(self) -> None:
        """测试带额外参数的提示词结构哈希。"""
        ticker = "sh.600519"
        date = "2024-01-15"
        analysts = ["analyst1"]
        kwargs = {"temperature": 0.5, "top_p": 0.9}
        result = hash_user_prompt_structural(ticker, date, analysts, **kwargs)
        assert len(result) == 64


class TestLLMRequest:
    """测试 LLMRequest 冻结数据类。"""

    def test_llm_request_creation_basic(self) -> None:
        """测试基本 LLMRequest 创建。"""
        request = LLMRequest(
            source="ta",
            provider="openai",
            model="agnes-3.0-flash",
            temperature=0.7,
            system_prompt_hash="abc123",
            user_prompt_hash="def456",
        )
        assert request.source == "ta"
        assert request.provider == "openai"
        assert request.model == "agnes-3.0-flash"
        assert request.temperature == 0.7
        assert request.system_prompt_hash == "abc123"
        assert request.user_prompt_hash == "def456"

    def test_llm_request_defaults(self) -> None:
        """测试 LLMRequest 默认值。"""
        request = LLMRequest()
        assert request.source == "external"
        assert request.provider == ""
        assert request.model == ""
        assert request.temperature is None
        assert request.top_p is None
        assert request.system_prompt_hash == ""
        assert request.user_prompt_hash == ""
        assert request.input_tokens is None
        assert request.output_tokens is None
        assert request.latency_sec == 0.0
        assert request.success is False
        assert request.error is None
        assert request.fetched_at is not None

    def test_llm_request_to_dict(self) -> None:
        """测试 to_dict 方法。"""
        request = LLMRequest(
            source="kronos",
            provider="deepseek",
            model="agnes-3.0-flash",
            temperature=0.8,
            input_tokens=150,
            output_tokens=80,
            latency_sec=2.5,
            success=True,
        )
        d = request.to_dict()
        assert d["source"] == "kronos"
        assert d["provider"] == "deepseek"
        assert d["model"] == "agnes-3.0-flash"
        assert d["temperature"] == 0.8
        assert d["input_tokens"] == 150
        assert d["output_tokens"] == 80
        assert d["latency_sec"] == 2.5
        assert d["success"] is True
        assert d["error"] is None
        assert "fetched_at" in d

    def test_llm_request_frozen(self) -> None:
        """测试 LLMRequest 是冻结数据类，不可修改。"""
        request = LLMRequest(
            source="ta",
            provider="openai",
            model="test-model",
        )
        with pytest.raises(Exception):  # FrozenInstanceError 是 Exception 的子类
            request.source = "modified"

    def test_llm_request_with_all_fields(self) -> None:
        """测试包含所有字段的 LLMRequest。"""
        request = LLMRequest(
            source="external",
            provider="anthropic",
            model="claude-3-opus-20240229",
            temperature=0.5,
            top_p=0.95,
            system_prompt_hash="hash_system_123",
            user_prompt_hash="hash_user_456",
            input_tokens=200,
            output_tokens=100,
            latency_sec=1.5,
            success=True,
            error=None,
        )
        # Verify all fields are set correctly
        assert request.source == "external"
        assert request.provider == "anthropic"
        assert request.model == "claude-3-opus-20240229"
        assert request.temperature == 0.5
        assert request.top_p == 0.95
        assert request.system_prompt_hash == "hash_system_123"
        assert request.user_prompt_hash == "hash_user_456"
        assert request.input_tokens == 200
        assert request.output_tokens == 100
        assert request.latency_sec == 1.5
        assert request.success is True
        assert request.error is None
