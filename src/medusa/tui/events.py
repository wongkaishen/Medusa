"""Event types pushed from the orchestrator worker thread to the TUI."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class PlanEvent:
    plan: Any  # Plan dataclass


@dataclass
class ScanProgressEvent:
    scanned: int


@dataclass
class ClassificationEvent:
    msg_id: str
    stage: str
    bucket: str | None
    verdict: str | None
    confidence: float | None


@dataclass
class ValidationBatchEvent:
    batch_index: int
    batch_count: int
    approved: int
    rejected: int
    parsed: bool


@dataclass
class ValidationCompleteEvent:
    validation: Any  # ValidationResult
    queue: list  # list[ValidatorRow]


@dataclass
class CommitResultEvent:
    msg_id: str
    ok: bool
    reason: str | None


@dataclass
class RunCompleteEvent:
    stats: dict


@dataclass
class RunErrorEvent:
    error: str


@dataclass
class LogEvent:
    text: str


@dataclass
class BrowserLogEvent:
    msg_id: str
    text: str
