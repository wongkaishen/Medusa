"""Anthropic-backed big-LLM client."""
from __future__ import annotations

from anthropic import Anthropic

from medusa.models.base import BigLlmProvider


class AnthropicLlm(BigLlmProvider):
    def __init__(self, *, model: str):
        self.model = model
        self._client = Anthropic()  # API key via ANTHROPIC_API_KEY env

    def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> str:
        msg = self._client.messages.create(
            model=self.model,
            system=system,
            messages=[{"role": "user", "content": user}],
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return msg.content[0].text
