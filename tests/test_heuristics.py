import json
from pathlib import Path

import pytest

from medusa.heuristics import Bucket, Message, classify_heuristic


@pytest.fixture
def messages():
    raw = json.loads(
        (Path(__file__).parent / "fixtures" / "sample_messages.json").read_text()
    )
    return [Message(**m) for m in raw]


def test_list_unsubscribe_header_flags(messages):
    promo1 = next(m for m in messages if m.id == "promo1")
    bucket, signal = classify_heuristic(promo1, [])
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "list_unsubscribe_header"


def test_bulk_domain_flags(messages):
    promo2 = next(m for m in messages if m.id == "promo2")
    bulk_domains = ["amazonses.com", "store.amazonses.com"]
    bucket, signal = classify_heuristic(promo2, bulk_domains)
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "bulk_sender_domain"


def test_personal_is_uncertain(messages):
    personal = next(m for m in messages if m.id == "personal1")
    bucket, signal = classify_heuristic(personal, [])
    assert bucket == Bucket.UNCERTAIN
    assert signal is None


def test_no_reply_local_part_flags_promo(messages):
    """no-reply@ now routes to CLEAR_PROMO; the validator decides the false-positive cases."""
    txn = next(m for m in messages if m.id == "txn1")
    bucket, signal = classify_heuristic(txn, [])
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "noreply_local_part"


def test_ambiguous_falls_through(messages):
    amb = next(m for m in messages if m.id == "ambiguous1")
    bucket, signal = classify_heuristic(amb, [])
    assert bucket == Bucket.UNCERTAIN
    assert signal is None


def test_body_unsub_uri_flags_promo():
    """A message with no header but a body-extracted unsub URI is CLEAR_PROMO."""
    msg = Message(
        id="x", **{"from": "alice@gmail.com"},
        subject="hi", snippet="?",
        body_unsub_uri="https://example.com/u/abc",
    )
    bucket, signal = classify_heuristic(msg, [])
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "body_unsub_link"


@pytest.mark.parametrize("local_part,should_match", [
    ("noreply", True),
    ("no-reply", True),
    ("donotreply", True),
    ("do-not-reply", True),
    ("do_not_reply", True),
    ("notifications", True),
    ("news", True),
    ("newsletter", True),
    ("updates", True),
    ("mailer", True),
    ("bounce", True),
    ("news.team", True),       # split pass: news in tokens
    ("team.news", True),       # split pass: news in tokens
    ("noreply.foo", True),     # split pass: noreply in tokens
    ("notmyrealnoreply", False),  # contains "noreply" as substring but not as token
    ("support", False),        # excluded from medium tier
    ("info", False),           # excluded from medium tier
    ("alice", False),
    ("alice.bob", False),
    ("", False),
])
def test_noreply_local_part_matching(local_part, should_match):
    msg = Message(id="x", **{"from": f"{local_part}@example.com"} if local_part else {"from": "@example.com"})
    bucket, signal = classify_heuristic(msg, [])
    if should_match:
        assert bucket == Bucket.CLEAR_PROMO
        assert signal == "noreply_local_part"
    else:
        assert bucket == Bucket.UNCERTAIN
        assert signal is None


def test_display_name_in_from_handled():
    """`Reddit <noreply@redditmail.com>` should still match the noreply rule."""
    msg = Message(id="x", **{"from": "Reddit <noreply@redditmail.com>"})
    bucket, signal = classify_heuristic(msg, [])
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "noreply_local_part"


def test_header_takes_priority_over_noreply():
    """When both header and noreply match, signal is the header (checked first)."""
    msg = Message(
        id="x", **{"from": "noreply@example.com"},
        list_unsubscribe="<https://x/u>",
    )
    bucket, signal = classify_heuristic(msg, [])
    assert bucket == Bucket.CLEAR_PROMO
    assert signal == "list_unsubscribe_header"
