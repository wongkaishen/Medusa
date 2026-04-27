"""Ollama-backed SLM client."""
from __future__ import annotations

from typing import Any

import ollama

from medusa.models.base import SlmProvider


class OllamaSlm(SlmProvider):
    def __init__(self, *, model: str, base_url: str):
        self.model = model
        self.base_url = base_url
        self._client = ollama.Client(host=base_url)

    def classify(self, prompt: str, *, options: dict[str, Any] | None = None) -> str:
        opts = {"temperature": 0.1, "num_predict": 200}
        if options:
            opts.update(options)
        resp = self._client.generate(
            model=self.model,
            prompt=prompt,
            format="json",
            options=opts,
        )
        return resp["response"]
