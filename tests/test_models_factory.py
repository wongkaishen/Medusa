import os
from unittest.mock import patch

import pytest

from medusa.config import MedusaConfig
from medusa.models.factory import get_big_llm, get_slm


def test_factory_returns_ollama_slm():
    cfg = MedusaConfig()
    slm = get_slm(cfg)
    assert slm.__class__.__name__ == "OllamaSlm"


@patch.dict(os.environ, {"GOOGLE_API_KEY": "stub"})
def test_factory_returns_google_for_default():
    cfg = MedusaConfig()
    big = get_big_llm(cfg)
    assert big.__class__.__name__ == "GoogleLlm"


@patch.dict(os.environ, {"ANTHROPIC_API_KEY": "stub"})
def test_factory_returns_anthropic_when_configured():
    cfg = MedusaConfig()
    cfg.big_llm.provider = "anthropic"
    cfg.big_llm.model = "claude-haiku-4-5-20251001"
    big = get_big_llm(cfg)
    assert big.__class__.__name__ == "AnthropicLlm"


def test_factory_raises_for_unimplemented_provider():
    cfg = MedusaConfig()
    cfg.big_llm.provider = "openai"
    with pytest.raises(NotImplementedError, match="openai"):
        get_big_llm(cfg)
