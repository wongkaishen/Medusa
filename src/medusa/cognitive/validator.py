"""Big-LLM tabular false-positive sweep over flagged rows."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal

from medusa.models.base import BigLlmProvider


@dataclass
class ValidatorRow:
    id: str
    sender: str
    subject: str
    snippet: str
    header_unsub: Literal["yes", "no"]
    source: Literal["heuristic", "slm"]
    slm_confidence: float | None
    slm_reason: str | None
    body_unsub_uri: str | None = None


@dataclass
class Rejection:
    id: str
    reason: str


@dataclass
class ValidationBatchTrace:
    batch_ids: list[str]
    raw_response: str
    parsed: bool


@dataclass
class ValidationResult:
    approved: list[str]
    rejected: list[Rejection]
    traces: list[ValidationBatchTrace] = field(default_factory=list)


_SYSTEM = """You are a final false-positive sweep. The local classifier flagged the rows below as promotional/newsletter. Confirm each or override.

Respond with strict JSON of shape:
{"approved": ["<id>", ...], "rejected": [{"id": "<id>", "reason": "<short>"}]}

Reject (move to rejected) any row that looks like personal correspondence, transactional notifications (statements, receipts, password resets, security alerts), or business mail the user clearly opted into. Keep (move to approved) anything that is generic marketing, newsletter, or bulk promo."""


def _format_table(rows: list[ValidatorRow]) -> str:
    lines = [
        "| id | sender | subject | snippet | header_unsub | body_unsub | source | slm_conf | slm_reason |",
        "|----|--------|---------|---------|--------------|------------|--------|----------|------------|",
    ]
    for r in rows:
        slm_conf = f"{r.slm_confidence:.2f}" if r.slm_confidence is not None else "-"
        body_unsub = "yes" if r.body_unsub_uri else "no"
        lines.append(
            f"| {r.id} | {r.sender} | {r.subject[:60]} | {r.snippet[:80]} | "
            f"{r.header_unsub} | {body_unsub} | {r.source} | {slm_conf} | "
            f"{(r.slm_reason or '-')[:30]} |"
        )
    return "\n".join(lines)


def _validate_batch(batch: list[ValidatorRow], big_llm: BigLlmProvider) -> ValidationResult:
    user = _format_table(batch)
    raw = big_llm.complete(system=_SYSTEM, user=user, max_tokens=4096)
    batch_ids = [r.id for r in batch]
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        return ValidationResult(
            approved=[],
            rejected=[Rejection(id=r.id, reason="validator_parse_error") for r in batch],
            traces=[ValidationBatchTrace(batch_ids=batch_ids, raw_response=raw, parsed=False)],
        )
    try:
        parsed = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return ValidationResult(
            approved=[],
            rejected=[Rejection(id=r.id, reason="validator_parse_error") for r in batch],
            traces=[ValidationBatchTrace(batch_ids=batch_ids, raw_response=raw, parsed=False)],
        )
    approved = list(parsed.get("approved", []))
    rejected = [
        Rejection(id=r["id"], reason=r.get("reason", ""))
        for r in parsed.get("rejected", [])
    ]
    return ValidationResult(
        approved=approved,
        rejected=rejected,
        traces=[ValidationBatchTrace(batch_ids=batch_ids, raw_response=raw, parsed=True)],
    )


def validate(
    rows: list[ValidatorRow], *, big_llm: BigLlmProvider, batch_max: int
) -> ValidationResult:
    approved: list[str] = []
    rejected: list[Rejection] = []
    traces: list[ValidationBatchTrace] = []
    for i in range(0, len(rows), batch_max):
        batch = rows[i:i + batch_max]
        res = _validate_batch(batch, big_llm)
        approved.extend(res.approved)
        rejected.extend(res.rejected)
        traces.extend(res.traces)
    return ValidationResult(approved=approved, rejected=rejected, traces=traces)
