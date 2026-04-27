"""Merged Synthesis + Reflection -- single big-LLM call."""
from __future__ import annotations

import json
from dataclasses import dataclass

from medusa.models.base import BigLlmProvider


@dataclass
class PostRunReport:
    user_report: str
    system_reflection: str


_SYSTEM = """You produce a post-run report for an email-unsubscribe agent. Respond with JSON of shape:
{"user_report": "<<= 5 sentences, plain English, addressed to the user>",
 "system_reflection": "<short list of patterns / FP risk / next-run advice>"}"""


def _fallback(stats: dict) -> PostRunReport:
    return PostRunReport(
        user_report=f"Run complete. Stats: {json.dumps(stats)}",
        system_reflection="(post-run LLM unavailable -- review audit log manually)",
    )


def post_run(*, stats: dict, big_llm: BigLlmProvider) -> PostRunReport:
    raw = big_llm.complete(system=_SYSTEM, user=json.dumps(stats), max_tokens=1024)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        return _fallback(stats)
    try:
        data = json.loads(raw[start:end + 1])
        return PostRunReport(
            user_report=data["user_report"],
            system_reflection=data["system_reflection"],
        )
    except (json.JSONDecodeError, KeyError):
        return _fallback(stats)
