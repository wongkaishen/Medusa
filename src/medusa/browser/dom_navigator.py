"""AI-powered DOM navigation: describe an element in plain English, get a CSS selector."""
from __future__ import annotations

import json
import re

from medusa.browser.engine import BrowserEngine
from medusa.models.base import BigLlmProvider


_SYSTEM = (
    "You are a browser automation assistant. "
    "Given a numbered DOM snapshot of visible interactive elements from a web page, "
    "identify the best CSS selector for the element described by the user.\n\n"
    "Rules:\n"
    "- Prefer attribute selectors like [name='q'] over positional ones.\n"
    "- If multiple elements match, pick the most specific one.\n"
    "- Reply ONLY with JSON: {\"selector\": \"<css selector>\", \"reasoning\": \"<one sentence>\"}"
)

_JSON_RE = re.compile(r'\{[^{}]*"selector"[^{}]*\}', re.DOTALL)


class AiDomNavigator:
    """Uses a BigLlmProvider to translate plain-English element descriptions into CSS selectors."""

    def __init__(self, engine: BrowserEngine, llm: BigLlmProvider):
        self.engine = engine
        self.llm = llm

    async def find_selector(self, description: str) -> str:
        snapshot = await self.engine.dom_snapshot()
        user_msg = f"DOM snapshot:\n{snapshot}\n\nFind the selector for: {description}"
        raw = self.llm.complete(
            system=_SYSTEM,
            user=user_msg,
            max_tokens=256,
            temperature=0.0,
        )
        m = _JSON_RE.search(raw)
        if not m:
            raise ValueError(f"LLM returned no valid JSON for selector lookup.\nResponse: {raw!r}")
        data = json.loads(m.group(0))
        selector = data.get("selector")
        if not selector:
            raise ValueError(f"LLM JSON missing 'selector' key: {data}")
        return selector

    async def click(self, description: str) -> None:
        selector = await self.find_selector(description)
        await self.engine.click_selector(selector)

    async def fill(self, description: str, text: str) -> None:
        selector = await self.find_selector(description)
        await self.engine.fill_selector(selector, text)
