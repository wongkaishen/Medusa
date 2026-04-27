import os
from unittest.mock import MagicMock, patch

import pytest

from medusa.models.google_llm import GoogleLlm


@patch.dict(os.environ, {"GOOGLE_API_KEY": "stub"})
@patch("medusa.models.google_llm.genai")
def test_complete_calls_generate_content(mock_genai):
    instance = mock_genai.Client.return_value
    instance.models.generate_content.return_value = MagicMock(text="hello world")
    llm = GoogleLlm(model="gemini-2.5-flash")
    out = llm.complete(system="sys", user="usr", max_tokens=100)
    assert out == "hello world"
    call = instance.models.generate_content.call_args
    assert call.kwargs["model"] == "gemini-2.5-flash"
    assert call.kwargs["contents"] == "usr"


@patch.dict(os.environ, {"GOOGLE_API_KEY": "stub"})
@patch("medusa.models.google_llm.genai")
def test_complete_returns_empty_string_when_text_is_none(mock_genai):
    instance = mock_genai.Client.return_value
    instance.models.generate_content.return_value = MagicMock(text=None)
    llm = GoogleLlm(model="gemini-2.5-flash")
    out = llm.complete(system="s", user="u")
    assert out == ""


@patch.dict(os.environ, {"GEMINI_API_KEY": "stub"}, clear=False)
@patch("medusa.models.google_llm.genai")
def test_accepts_gemini_api_key_env_var(mock_genai):
    """Either GOOGLE_API_KEY or GEMINI_API_KEY works."""
    os.environ.pop("GOOGLE_API_KEY", None)
    instance = mock_genai.Client.return_value
    instance.models.generate_content.return_value = MagicMock(text="x")
    llm = GoogleLlm(model="gemini-2.5-flash")
    llm.complete(system="s", user="u")
    # Client was constructed with the GEMINI_API_KEY value
    assert mock_genai.Client.call_args.kwargs.get("api_key") == "stub"
