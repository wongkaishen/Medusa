from unittest.mock import MagicMock

import pytest

from medusa.audit import AuditLog
from medusa.gateway import (
    Gateway,
    GatewayError,
    LabelNotAllowed,
    RunState,
    SchemaInvalid,
    UriNotFromHeader,
    WriteCapExceeded,
)
from medusa.idempotency import IdempotencyCache


@pytest.fixture
def state():
    return RunState(
        run_id="r1",
        max_writes_per_run=2,
        observed_unsub_uris={"m1": {"https://vendor.com/u/abc"}},
    )


@pytest.fixture
def gw(tmp_path, state):
    audit = AuditLog(tmp_path / "audit.jsonl")
    idem = IdempotencyCache(tmp_path / "idem.db")
    shim = MagicMock()
    shim.call_tool.return_value = {"is_error": False, "content": [{"text": "ok"}]}
    return Gateway(shim_client=shim, audit=audit, idempotency=idem)


def test_invalid_args_rejected_before_dispatch(gw, state):
    gw.shim_client.call_tool.reset_mock()
    with pytest.raises(SchemaInvalid):
        gw.call("list_messages", {"page_size": "fifty"}, run_state=state)
    gw.shim_client.call_tool.assert_not_called()


def test_label_allowlist_blocks_other_labels(gw, state):
    # Schema enum already blocks this; gateway has a defence-in-depth check too.
    with pytest.raises((LabelNotAllowed, SchemaInvalid)):
        gw.call("move_to_label", {"message_id": "m1", "label": "Trash"}, run_state=state)
    gw.shim_client.call_tool.assert_not_called()


def test_write_cap_enforced(gw, state):
    state.max_writes_per_run = 1
    # first write: succeeds, consumes budget
    gw.call("move_to_label", {"message_id": "m1", "label": "Unsubscribe"}, run_state=state)
    # second write: cap reached
    with pytest.raises(WriteCapExceeded):
        gw.call("move_to_label", {"message_id": "m2", "label": "Unsubscribe"}, run_state=state)


def test_rfc8058_uri_must_come_from_header(gw, state):
    with pytest.raises(UriNotFromHeader):
        gw.call(
            "trigger_rfc8058_post",
            {"message_id": "m1", "uri": "https://hallucinated.com/u"},
            run_state=state,
        )


def test_rfc8058_observed_uri_passes(gw, state):
    out = gw.call(
        "trigger_rfc8058_post",
        {"message_id": "m1", "uri": "https://vendor.com/u/abc"},
        run_state=state,
    )
    assert out["is_error"] is False


def test_idempotency_dedupes_writes(gw, state):
    args = {"message_id": "m1", "label": "Unsubscribe"}
    gw.call("move_to_label", args, run_state=state)
    gw.shim_client.call_tool.reset_mock()
    gw.call("move_to_label", args, run_state=state)
    gw.shim_client.call_tool.assert_not_called()  # 2nd call deduped


def test_audit_appended_per_call(gw, state, tmp_path):
    gw.call("list_messages", {"query": "a"}, run_state=state)
    log_text = (tmp_path / "audit.jsonl").read_text()
    assert "list_messages" in log_text
