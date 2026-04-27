"""Zero-cost rule engine for promotional-mail classification."""
from __future__ import annotations

from enum import Enum


class Bucket(str, Enum):
    CLEAR_PROMO = "clear_promo"
    CLEAR_KEEP = "clear_keep"
    UNCERTAIN = "uncertain"


class Message:
    """Email metadata + headers (no body — bodies are fetched lazily on escalation).

    `from_` carries the From header (Python's `from` is a keyword).
    """

    def __init__(self, **kwargs):
        self.id: str = kwargs["id"]
        self.from_: str = kwargs.get("from", kwargs.get("from_", ""))
        self.to: str = kwargs.get("to", "")
        self.subject: str = kwargs.get("subject", "")
        self.snippet: str = kwargs.get("snippet", "")
        self.list_unsubscribe: str | None = kwargs.get("list_unsubscribe")
        self.list_unsubscribe_post: str | None = kwargs.get("list_unsubscribe_post")

    @property
    def sender_domain(self) -> str:
        if "@" in self.from_:
            return self.from_.rsplit("@", 1)[1].lower().strip("> ")
        return ""


def classify_heuristic(msg: Message, bulk_sender_domains: list[str]) -> Bucket:
    """Apply the deterministic rule funnel.

    Order:
      1. List-Unsubscribe header present -> CLEAR_PROMO (RFC 2369 signal).
      2. Sender domain matches bulk-mail allowlist -> CLEAR_PROMO.
      3. Otherwise -> UNCERTAIN (SLM and validator decide).

    We deliberately do NOT short-circuit personal-looking mail to CLEAR_KEEP
    here -- we let the SLM see it, because heuristic CLEAR_KEEP would skip
    review entirely (asymmetric-cost choice from the spec).
    """
    if msg.list_unsubscribe:
        return Bucket.CLEAR_PROMO
    if msg.sender_domain and msg.sender_domain in bulk_sender_domains:
        return Bucket.CLEAR_PROMO
    return Bucket.UNCERTAIN
