import json
from unittest.mock import MagicMock

from medusa.cognitive.validator import ValidatorRow, validate


def test_validator_partitions_approved_and_rejected():
    big = MagicMock()
    big.complete.return_value = json.dumps({
        "approved": ["m1", "m3"],
        "rejected": [{"id": "m2", "reason": "personal correspondence"}],
    })
    rows = [
        ValidatorRow(id="m1", sender="news@v.co", subject="weekly", snippet="...",
                     header_unsub="yes", source="heuristic", slm_confidence=None, slm_reason=None),
        ValidatorRow(id="m2", sender="alice@gmail.com", subject="hi", snippet="...",
                     header_unsub="no", source="slm", slm_confidence=0.4, slm_reason="generic"),
        ValidatorRow(id="m3", sender="deals@x.com", subject="sale", snippet="...",
                     header_unsub="yes", source="slm", slm_confidence=0.95, slm_reason="bulk discount"),
    ]
    out = validate(rows, big_llm=big, batch_max=200)
    assert set(out.approved) == {"m1", "m3"}
    assert out.rejected[0].id == "m2"


def test_validator_splits_when_over_batch_max():
    big = MagicMock()
    big.complete.side_effect = [
        json.dumps({"approved": ["m1"], "rejected": []}),
        json.dumps({"approved": ["m2"], "rejected": []}),
    ]
    rows = [
        ValidatorRow(id=f"m{i}", sender="x@y", subject="s", snippet="x",
                     header_unsub="no", source="slm", slm_confidence=0.9, slm_reason="r")
        for i in (1, 2)
    ]
    out = validate(rows, big_llm=big, batch_max=1)
    assert big.complete.call_count == 2
    assert set(out.approved) == {"m1", "m2"}
