"""Cleanup session: pagination + trashing via fake MCP shim."""
import json
from unittest.mock import MagicMock, patch

import pytest

from medusa.config import MedusaConfig
from medusa.tui.cleanup import CleanupError, CleanupSession


def _fake_shim_for_cleanup(messages_per_page, pages):
    """Returns a MagicMock shim where list_messages paginates through `pages` lists."""
    shim = MagicMock()
    state = {"page": 0}

    def call_tool(name, args):
        if name == "list_messages":
            i = state["page"]
            if i >= len(pages):
                return {"is_error": False, "content": [{"text": json.dumps(
                    {"messages": [], "next_page_token": None}
                )}]}
            page = pages[i]
            state["page"] += 1
            next_token = f"tok{i+1}" if i + 1 < len(pages) else None
            return {"is_error": False, "content": [{"text": json.dumps({
                "messages": page, "next_page_token": next_token,
            })}]}
        if name == "trash_message":
            return {"is_error": False, "content": [{"text": json.dumps({
                "message_id": args["message_id"], "action": "trash",
            })}]}
        return {"is_error": False, "content": [{"text": "{}"}]}

    shim.call_tool.side_effect = call_tool
    shim.start = MagicMock()
    shim.stop = MagicMock()
    return shim


def _msg(mid, sender="x@y", subject="s", snippet=""):
    return {"id": mid, "from": sender, "subject": subject, "snippet": snippet,
            "list_unsubscribe": None, "list_unsubscribe_post": None}


@pytest.fixture
def session(tmp_path, monkeypatch):
    cfg = MedusaConfig()
    cfg.paths.state_dir = tmp_path
    cfg.caps.max_writes_per_run = 3

    # Pre-populate vault with a fake token so start() doesn't fail.
    monkeypatch.setenv("MEDUSA_KEY", "test-key-only-for-tests")
    from medusa.vault import Vault, generate_key
    monkeypatch.setenv("MEDUSA_KEY", generate_key())
    Vault(tmp_path / "credentials.json").store({
        "access_token": "stub", "refresh_token": "stub",
        "client_id": "id", "client_secret": "sec",
    })

    sess = CleanupSession(cfg)
    fake_shim = _fake_shim_for_cleanup(messages_per_page=2, pages=[
        [_msg("a", "alice@x.com", "newsletter A"),
         _msg("b", "bob@y.com",   "newsletter B")],
        [_msg("c", "carol@z.com", "newsletter C")],
    ])

    # Patch the ShimClient constructor used inside session.start()
    with patch("medusa.tui.cleanup.ShimClient", return_value=fake_shim):
        sess.start()
    yield sess
    sess.stop()


def test_fetch_paginates_full_label(session):
    p1, tok1 = session.fetch_label_page()
    assert [m.id for m in p1] == ["a", "b"]
    assert tok1 == "tok1"
    p2, tok2 = session.fetch_label_page(page_token=tok1)
    assert [m.id for m in p2] == ["c"]
    assert tok2 is None


def test_trash_records_to_commits_and_returns_ok(session):
    ok, reason = session.trash("a")
    assert ok is True
    assert reason is None
    commits_path = session.run_dir / "commits.jsonl"
    rows = [json.loads(line) for line in commits_path.read_text().splitlines()]
    assert rows == [
        {"id": "a", "action": "trash", "ok": True, "source": "cleanup"},
    ]


def test_trash_respects_write_cap(session):
    # cfg.caps.max_writes_per_run was set to 3 in the fixture.
    for mid in ("a", "b", "c"):
        ok, reason = session.trash(mid)
        assert ok is True, (mid, reason)
    ok, reason = session.trash("d")
    assert ok is False
    assert reason == "write_capped"


def test_fetch_query_uses_correct_label_filter(session):
    session.fetch_label_page()
    # First call to call_tool is list_messages with our query
    name, args = session._gateway.shim_client.call_tool.call_args_list[0].args
    assert name == "list_messages"
    assert args["query"] == "label:Unsubscribe -in:trash"
