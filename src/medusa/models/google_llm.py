"""Google Gemini big-LLM client."""
from __future__ import annotations

import os

from google import genai
from google.genai import types

from medusa.models.base import BigLlmProvider


class GoogleLlm(BigLlmProvider):
    def __init__(self, *, model: str):
        self.model = model
        api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        self._client = genai.Client(api_key=api_key)

    def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> str:
        response = self._client.models.generate_content(
            model=self.model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=temperature,
                max_output_tokens=max_tokens,
                # Medusa's big-LLM calls all emit short structured JSON; thinking
                # would silently consume max_output_tokens and yield empty text
                # for larger payloads (e.g. 70-row validator batches).
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return response.text or ""
