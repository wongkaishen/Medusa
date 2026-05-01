"""Zero-cost rule engine for promotional-mail classification."""
from __future__ import annotations

import re
from enum import Enum


class Bucket(str, Enum):
    CLEAR_PROMO = "clear_promo"
    CLEAR_KEEP = "clear_keep"
    UNCERTAIN = "uncertain"


# Local-part tokens that mark a sender as bulk/transactional (medium tier).
# Matched two ways: unsplit (catches "no-reply") and split on .-_ (catches "news.team").
_NOREPLY_TOKENS = frozenset({
    "noreply", "no-reply", "donotreply", "do-not-reply", "do_not_reply",
    "notifications", "news", "newsletter", "updates", "mailer", "mail",
    "bounce",
})

_LOCAL_PART_SPLIT = re.compile(r"[._-]")


class Message:
    """Email metadata + headers (no body — bodies are fetched lazily on escalation).

    `from_` carries the From header (Python's `from` is a keyword).
    `body_unsub_uri` is populated by the orchestrator's body-extraction step
    when a `List-Unsubscribe` header is absent but an unsubscribe link is
    found in the message body.
    """

    def __init__(self, **kwargs):
        self.id: str = kwargs["id"]
        self.from_: str = kwargs.get("from", kwargs.get("from_", ""))
        self.to: str = kwargs.get("to", "")
        self.subject: str = kwargs.get("subject", "")
        self.snippet: str = kwargs.get("snippet", "")
        self.list_unsubscribe: str | None = kwargs.get("list_unsubscribe")
        self.list_unsubscribe_post: str | None = kwargs.get("list_unsubscribe_post")
        self.body_unsub_uri: str | None = kwargs.get("body_unsub_uri")

    @property
    def sender_domain(self) -> str:
        if "@" in self.from_:
            return self.from_.rsplit("@", 1)[1].lower().strip("> ")
        return ""

    @property
    def sender_local_part(self) -> str:
        if "@" not in self.from_:
            return ""
        # Strip display name like "Reddit <noreply@redditmail.com>" -> "noreply@redditmail.com"
        addr = self.from_.rsplit("<", 1)[-1].split(">", 1)[0] if "<" in self.from_ else self.from_
        return addr.rsplit("@", 1)[0].lower().strip()


def _matches_noreply(local_part: str) -> bool:
    """True if the local-part identifies a bulk/transactional sender."""
    if not local_part:
        return False
    if local_part in _NOREPLY_TOKENS:
        return True
    tokens = {t for t in _LOCAL_PART_SPLIT.split(local_part) if t}
    return bool(tokens & _NOREPLY_TOKENS)


def classify_heuristic(
    msg: Message, bulk_sender_domains: list[str]
) -> tuple[Bucket, str | None]:
    """Apply the deterministic rule funnel.

    Returns (bucket, signal). `signal` names which rule fired for CLEAR_PROMO,
    or None for UNCERTAIN. Order:

      1. List-Unsubscribe header present  -> CLEAR_PROMO ("list_unsubscribe_header")
      2. Sender local-part marks bulk     -> CLEAR_PROMO ("noreply_local_part")
      3. Sender domain in bulk allowlist  -> CLEAR_PROMO ("bulk_sender_domain")
      4. Body-extracted unsub link found  -> CLEAR_PROMO ("body_unsub_link")
      5. Otherwise                        -> UNCERTAIN (None)

    We deliberately do NOT short-circuit personal-looking mail to CLEAR_KEEP
    here -- we let the SLM see it, because heuristic CLEAR_KEEP would skip
    review entirely (asymmetric-cost choice from the spec).
    """
    if msg.list_unsubscribe:
        return Bucket.CLEAR_PROMO, "list_unsubscribe_header"
    if _matches_noreply(msg.sender_local_part):
        return Bucket.CLEAR_PROMO, "noreply_local_part"
    if msg.sender_domain and msg.sender_domain in bulk_sender_domains:
        return Bucket.CLEAR_PROMO, "bulk_sender_domain"
    if msg.body_unsub_uri:
        return Bucket.CLEAR_PROMO, "body_unsub_link"
    return Bucket.UNCERTAIN, None
