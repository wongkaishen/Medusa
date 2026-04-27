from unittest.mock import MagicMock

import pytest

from medusa.cognitive.classifier import classify
from medusa.heuristics import Message


def _msg(id="m", **kw):
    return Message(
        id=id,
        **{
            "from": kw.get("from_", "x@y.com"),
            "subject": kw.get("subject", ""),
            "snippet": kw.get("snippet", ""),
            "list_unsubscribe": kw.get("list_unsubscribe"),
            "list_unsubscribe_post": kw.get("list_unsubscribe_post"),
        },
    )


def test_classify_parses_clean_json():
    slm = MagicMock()
    slm.classify.return_value = '{"verdict": "flag", "confidence": 0.92, "reason": "newsletter"}'
    out = classify(_msg(), slm=slm, confidence_floor=0.7)
    assert out.verdict == "flag"
    assert out.confidence == 0.92


def test_classify_parses_json_with_trailing_junk():
    slm = MagicMock()
    slm.classify.return_value = (
        '  here is my answer: {"verdict": "keep", "confidence": 0.8, "reason": "personal"} thanks!'
    )
    out = classify(_msg(), slm=slm, confidence_floor=0.7)
    assert out.verdict == "keep"


def test_classify_failsafe_on_parse_error():
    slm = MagicMock()
    slm.classify.return_value = "I don't know how to JSON"
    out = classify(_msg(), slm=slm, confidence_floor=0.7)
    assert out.verdict == "keep"
    assert out.confidence == 0.0
    assert out.reason == "parse_error"


def test_low_confidence_flag_stays_flag_but_marked():
    """Low-conf flags go to validator; we do NOT silently demote to keep here."""
    slm = MagicMock()
    slm.classify.return_value = '{"verdict": "flag", "confidence": 0.4, "reason": "maybe"}'
    out = classify(_msg(), slm=slm, confidence_floor=0.7)
    assert out.verdict == "flag"
    assert out.confidence == 0.4
    assert out.low_confidence is True
