"""Per-message SLM classifier with robust JSON parsing + confidence floor."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from medusa.heuristics import Message
from medusa.models.base import SlmProvider


_PROMPT_TEMPLATE = """You classify a single email as promotional/newsletter ("flag") or personal/transactional ("keep").
Reply ONLY with JSON of shape: {{"verdict": "flag" | "keep", "confidence": 0.0-1.0, "reason": "<at most 15 words>"}}.

From: {from_}
To: {to_}
Subject: {subject}
List-Unsubscribe: {list_unsub}
Snippet: {snippet}
"""


class _RawVerdict(BaseModel):
    verdict: Literal["flag", "keep"]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


@dataclass
class SlmVerdict:
    verdict: Literal["flag", "keep"]
    confidence: float
    reason: str
    low_confidence: bool


_JSON_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)


def _build_prompt(msg: Message) -> str:
    return _PROMPT_TEMPLATE.format(
        from_=msg.from_,
        to_="me",
        subject=msg.subject[:200],
        list_unsub=msg.list_unsubscribe or "absent",
        snippet=msg.snippet[:200],
    )


def classify(msg: Message, *, slm: SlmProvider, confidence_floor: float) -> SlmVerdict:
    raw = slm.classify(_build_prompt(msg))
    match = _JSON_RE.search(raw)
    if not match:
        return SlmVerdict(verdict="keep", confidence=0.0, reason="parse_error", low_confidence=True)
    try:
        parsed = _RawVerdict.model_validate_json(match.group(0))
    except ValidationError:
        return SlmVerdict(verdict="keep", confidence=0.0, reason="parse_error", low_confidence=True)
    return SlmVerdict(
        verdict=parsed.verdict,
        confidence=parsed.confidence,
        reason=parsed.reason,
        low_confidence=parsed.confidence < confidence_floor,
    )
