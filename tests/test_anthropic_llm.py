import os
from unittest.mock import MagicMock, patch

import pytest

from medusa.models.anthropic_llm import AnthropicLlm


@patch.dict(os.environ, {"ANTHROPIC_API_KEY": "stub"})
@patch("medusa.models.anthropic_llm.Anthropic")
def test_complete_calls_messages_create(mock_class):
    instance = mock_class.return_value
    instance.messages.create.return_value = MagicMock(
        content=[MagicMock(text="hello world")]
    )
    llm = AnthropicLlm(model="claude-haiku-4-5-20251001")
    out = llm.complete(system="sys", user="usr", max_tokens=100)
    assert out == "hello world"
    call = instance.messages.create.call_args
    assert call.kwargs["model"] == "claude-haiku-4-5-20251001"
    assert call.kwargs["system"] == "sys"
    assert call.kwargs["messages"] == [{"role": "user", "content": "usr"}]
    assert call.kwargs["max_tokens"] == 100


@patch.dict(os.environ, {"ANTHROPIC_API_KEY": "stub"})
@patch("medusa.models.anthropic_llm.Anthropic")
def test_complete_default_temperature_is_zero(mock_class):
    instance = mock_class.return_value
    instance.messages.create.return_value = MagicMock(content=[MagicMock(text="x")])
    llm = AnthropicLlm(model="claude-haiku-4-5-20251001")
    llm.complete(system="s", user="u")
    assert instance.messages.create.call_args.kwargs["temperature"] == 0.0
