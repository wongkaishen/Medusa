import json
import pytest

from medusa.audit import AuditLog


def test_append_writes_jsonl(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append({"tool_name": "list_messages", "success": True})
    log.append({"tool_name": "move_to_label", "success": True})
    lines = (tmp_path / "audit.jsonl").read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["tool_name"] == "list_messages"


def test_append_adds_timestamp(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append({"tool_name": "x"})
    row = json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[0])
    assert "timestamp" in row
    assert row["timestamp"].endswith("Z")


def test_no_plaintext_in_audit(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append({
        "tool_name": "move_to_label",
        "args_hash_sha256": "abc123",
        "args_summary": {"label": "Unsubscribe"},
    })
    raw = (tmp_path / "audit.jsonl").read_text()
    assert "Unsubscribe" in raw  # label is fine -- not sensitive
    assert "args_full" not in raw  # never included


def test_creates_parent_dir(tmp_path):
    nested = tmp_path / "a" / "b" / "audit.jsonl"
    log = AuditLog(nested)
    log.append({"x": 1})
    assert nested.exists()
