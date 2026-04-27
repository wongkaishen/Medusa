"""LLM provider interfaces."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class SlmProvider(ABC):
    @abstractmethod
    def classify(self, prompt: str, *, options: dict[str, Any] | None = None) -> str:
        """Return the raw model output (caller parses JSON)."""


class BigLlmProvider(ABC):
    @abstractmethod
    def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> str:
        """Return the assistant's text response."""
