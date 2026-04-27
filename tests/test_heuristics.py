import json
from pathlib import Path

import pytest

from medusa.heuristics import Bucket, classify_heuristic, Message


@pytest.fixture
def messages():
    raw = json.loads(
        (Path(__file__).parent / "fixtures" / "sample_messages.json").read_text()
    )
    return [Message(**m) for m in raw]


def test_list_unsubscribe_header_flags(messages):
    promo1 = next(m for m in messages if m.id == "promo1")
    assert classify_heuristic(promo1, []) == Bucket.CLEAR_PROMO


def test_bulk_domain_flags(messages):
    promo2 = next(m for m in messages if m.id == "promo2")
    bulk_domains = ["amazonses.com", "store.amazonses.com"]
    assert classify_heuristic(promo2, bulk_domains) == Bucket.CLEAR_PROMO


def test_personal_is_uncertain(messages):
    personal = next(m for m in messages if m.id == "personal1")
    assert classify_heuristic(personal, []) == Bucket.UNCERTAIN


def test_no_reply_prefix_uncertain(messages):
    """no-reply@ alone is ambiguous (could be transactional)."""
    txn = next(m for m in messages if m.id == "txn1")
    assert classify_heuristic(txn, []) == Bucket.UNCERTAIN


def test_ambiguous_falls_through(messages):
    amb = next(m for m in messages if m.id == "ambiguous1")
    assert classify_heuristic(amb, []) == Bucket.UNCERTAIN
