import pytest

from medusa.tools import Tool, GMAIL_TOOLS


def test_gmail_tools_has_expected_set():
    names = {t.name for t in GMAIL_TOOLS}
    assert names == {
        "list_messages",
        "get_message",
        "move_to_label",
        "trash_message",
        "trigger_rfc8058_post",
    }


def test_trash_message_is_write_with_no_permanent_delete_tool():
    trash = next(t for t in GMAIL_TOOLS if t.name == "trash_message")
    assert trash.sensitivity == "write"
    assert trash.idempotency_key_param == "message_id"
    # Defence-in-depth: the catalog must never expose a permanent-delete tool.
    forbidden = {"delete_message", "permanent_delete", "purge_message"}
    assert {t.name for t in GMAIL_TOOLS}.isdisjoint(forbidden)


def test_move_to_label_is_write():
    move = next(t for t in GMAIL_TOOLS if t.name == "move_to_label")
    assert move.sensitivity == "write"
    assert move.idempotency_key_param == "message_id"


def test_move_to_label_enforces_label_enum():
    move = next(t for t in GMAIL_TOOLS if t.name == "move_to_label")
    label_schema = move.input_schema["properties"]["label"]
    assert label_schema["enum"] == ["Unsubscribe"]


def test_rfc8058_is_send():
    post = next(t for t in GMAIL_TOOLS if t.name == "trigger_rfc8058_post")
    assert post.sensitivity == "send"


def test_rfc8058_uri_must_be_https():
    post = next(t for t in GMAIL_TOOLS if t.name == "trigger_rfc8058_post")
    pat = post.input_schema["properties"]["uri"]["pattern"]
    assert pat.startswith("^https://")
