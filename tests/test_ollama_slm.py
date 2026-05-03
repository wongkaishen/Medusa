from unittest.mock import MagicMock, patch

import pytest

from medusa.models.ollama_slm import OllamaSlm


def _mock_response(text: str) -> MagicMock:
    """Return a mock that mimics ollama>=0.4 GenerateResponse (attribute access)."""
    return MagicMock(response=text)


@patch("medusa.models.ollama_slm.ollama")
def test_classify_calls_ollama_generate(mock_ollama):
    mock_ollama.Client.return_value.generate.return_value = _mock_response(
        '{"verdict": "flag", "confidence": 0.9, "reason": "newsletter"}'
    )
    slm = OllamaSlm(model="gemma3:4b", base_url="http://localhost:11434")
    result = slm.classify("classify me")
    assert "flag" in result


@patch("medusa.models.ollama_slm.ollama")
def test_classify_passes_format_json(mock_ollama):
    mock_ollama.Client.return_value.generate.return_value = _mock_response("{}")
    slm = OllamaSlm(model="gemma3:4b", base_url="http://localhost:11434")
    slm.classify("p")
    call = mock_ollama.Client.return_value.generate.call_args
    assert call.kwargs.get("format") == "json"


@patch("medusa.models.ollama_slm.ollama")
def test_classify_low_temperature(mock_ollama):
    mock_ollama.Client.return_value.generate.return_value = _mock_response("{}")
    slm = OllamaSlm(model="gemma3:4b", base_url="http://localhost:11434")
    slm.classify("p")
    call = mock_ollama.Client.return_value.generate.call_args
    options = call.kwargs.get("options", {})
    assert options.get("temperature", 1.0) <= 0.2
