"""Big-LLM bounded planner."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

from medusa.models.base import BigLlmProvider


@dataclass
class Plan:
    strategy: str
    scan_pages: int
    page_size: int
    classify_batch: int
    stop_conditions: list[str]


_SYSTEM = """You are planning a bounded email-scanning run. Return ONLY a JSON object of shape:
{"strategy": "<short label>", "scan_pages": <int>, "page_size": <int 1-100>, "classify_batch": <int>, "stop_conditions": ["scanned_all", "hit_move_cap"]}.

Constraints: do not exceed the caps given; page_size between 1 and 100; total scan_pages * page_size should cover the inbox estimate but not far overshoot."""


def _fallback_plan(total: int, classify_batch_size: int) -> Plan:
    page_size = 50
    return Plan(
        strategy="fallback_safe",
        scan_pages=max(1, math.ceil(total / page_size)),
        page_size=page_size,
        classify_batch=classify_batch_size,
        stop_conditions=["scanned_all", "hit_move_cap"],
    )


def plan(
    *,
    total_estimate: int,
    scan_window: str,
    max_writes: int,
    classify_batch_size: int,
    big_llm: BigLlmProvider,
) -> Plan:
    user = json.dumps({
        "total_estimate": total_estimate,
        "scan_window": scan_window,
        "caps": {
            "max_writes_per_run": max_writes,
            "classify_batch_size": classify_batch_size,
        },
    })
    raw = big_llm.complete(system=_SYSTEM, user=user, max_tokens=512)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        return _fallback_plan(total_estimate, classify_batch_size)
    try:
        data = json.loads(raw[start:end + 1])
        return Plan(
            strategy=data["strategy"],
            scan_pages=int(data["scan_pages"]),
            page_size=int(data["page_size"]),
            classify_batch=int(data["classify_batch"]),
            stop_conditions=list(data["stop_conditions"]),
        )
    except (json.JSONDecodeError, KeyError, ValueError):
        return _fallback_plan(total_estimate, classify_batch_size)
