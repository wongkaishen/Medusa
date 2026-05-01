import json
from unittest.mock import MagicMock

import pytest

from medusa.audit import AuditLog
from medusa.config import MedusaConfig
from medusa.gateway import Gateway
from medusa.idempotency import IdempotencyCache
from medusa.orchestrator import Orchestrator, OrchestratorOptions
from medusa.runs.writer import RunWriter


@pytest.fixture
def stubs(tmp_path):
    cfg = MedusaConfig()
    cfg.paths.state_dir = tmp_path
    cfg.caps.max_writes_per_run = 10

    audit = AuditLog(tmp_path / "audit.jsonl")
    idem = IdempotencyCache(tmp_path / "idem.db")

    shim = MagicMock()

    def call_tool(name, args):
        if name == "list_messages":
            # The first call (estimate probe) and the main scan get the same payload
            return {
                "is_error": False,
                "content": [{
                    "text": json.dumps({
                        "messages": [
                            {
                                "id": "m1",
                                "from": "newsletter@vercel.com",
                                "subject": "weekly",
                                "snippet": "...",
                                "list_unsubscribe": "<https://v.co/u>",
                                "list_unsubscribe_post": "List-Unsubscribe=One-Click",
                            },
                            {
                                "id": "m2",
                                "from": "alice@gmail.com",
                                "subject": "lunch",
                                "snippet": "?",
                                "list_unsubscribe": None,
                                "list_unsubscribe_post": None,
                            },
                        ],
                        "next_page_token": None,
                    })
                }],
            }
        if name == "move_to_label":
            return {"is_error": False, "content": [{"text": json.dumps({"ok": True})}]}
        return {"is_error": False, "content": [{"text": "{}"}]}

    shim.call_tool.side_effect = call_tool

    gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
    rw = RunWriter(state_dir=tmp_path)

    slm = MagicMock()
    slm.classify.return_value = '{"verdict": "keep", "confidence": 0.9, "reason": "ok"}'

    big = MagicMock()
    big.complete.side_effect = [
        # planner
        json.dumps({
            "strategy": "fast", "scan_pages": 1, "page_size": 50,
            "classify_batch": 25, "stop_conditions": ["scanned_all"],
        }),
        # validator
        json.dumps({"approved": ["m1"], "rejected": []}),
        # post-run
        json.dumps({"user_report": "Moved 1.", "system_reflection": "ok"}),
    ]

    return cfg, gw, rw, slm, big


def test_dry_run_does_not_commit(stubs):
    cfg, gw, rw, slm, big = stubs
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(commit=False, rfc8058=False),
    )
    orch.run()
    calls = [c.args[0] for c in gw.shim_client.call_tool.call_args_list]
    assert "move_to_label" not in calls
    assert (rw.run_dir / "report.md").exists()


def test_commit_moves_approved(stubs):
    cfg, gw, rw, slm, big = stubs
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(commit=True, rfc8058=False, auto_confirm=True),
    )
    orch.run()
    calls = [c.args[0] for c in gw.shim_client.call_tool.call_args_list]
    assert calls.count("move_to_label") == 1


def test_body_link_extraction_promotes_uncertain_to_clear_promo(tmp_path):
    """A message with no header and a non-noreply From, but with an unsub link
    in the body, must reach the validator (not the SLM)."""
    import base64
    from medusa.audit import AuditLog
    from medusa.config import MedusaConfig
    from medusa.gateway import Gateway
    from medusa.idempotency import IdempotencyCache
    from medusa.runs.writer import RunWriter

    cfg = MedusaConfig()
    cfg.paths.state_dir = tmp_path
    audit = AuditLog(tmp_path / "audit.jsonl")
    idem = IdempotencyCache(tmp_path / "idem.db")
    shim = MagicMock()

    html = '<a href="https://x.com/u/abc">unsubscribe here</a>'
    body_b64 = base64.urlsafe_b64encode(html.encode()).decode().rstrip("=")

    def call_tool(name, args):
        if name == "list_messages":
            return {
                "is_error": False,
                "content": [{"text": json.dumps({
                    "messages": [{
                        "id": "m1",
                        "from": "alice@somecompany.com",  # not noreply
                        "subject": "interesting question?",
                        "snippet": "...",
                        "list_unsubscribe": None,
                        "list_unsubscribe_post": None,
                    }],
                    "next_page_token": None,
                })}],
            }
        if name == "get_message":
            return {
                "is_error": False,
                "content": [{"text": json.dumps({
                    "id": "m1",
                    "payload": {"mimeType": "text/html", "body": {"data": body_b64}},
                })}],
            }
        return {"is_error": False, "content": [{"text": "{}"}]}

    shim.call_tool.side_effect = call_tool
    gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
    rw = RunWriter(state_dir=tmp_path)
    slm = MagicMock()
    # SLM should never be called for this message (heuristic upgrades to CLEAR_PROMO)
    slm.classify.side_effect = AssertionError("SLM was called but body link should have promoted to CLEAR_PROMO")
    big = MagicMock()
    big.complete.side_effect = [
        json.dumps({"strategy": "f", "scan_pages": 1, "page_size": 10,
                    "classify_batch": 25, "stop_conditions": []}),
        json.dumps({"approved": ["m1"], "rejected": []}),
        json.dumps({"user_report": "ok", "system_reflection": "ok"}),
    ]
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(commit=False, rfc8058=False),
    )
    orch.run()

    # The classification record should carry the body_unsub_link signal.
    records = [
        json.loads(line)
        for line in (rw.run_dir / "classifications.jsonl").read_text().splitlines()
    ]
    assert len(records) == 1
    assert records[0]["bucket"] == "clear_promo"
    assert records[0]["signal"] == "body_unsub_link"
    assert records[0]["uri_host"] == "x.com"


def test_commit_trash_action_uses_trash_tool(stubs):
    cfg, gw, rw, slm, big = stubs
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(
            commit=True, rfc8058=False, auto_confirm=True, action="trash"
        ),
    )
    orch.run()
    calls = [c.args[0] for c in gw.shim_client.call_tool.call_args_list]
    assert calls.count("trash_message") == 1
    assert "move_to_label" not in calls
    assert orch._stats["trashed"] == 1
    assert orch._stats["moved"] == 0


def test_rfc8058_2xx_counted_as_success():
    """When the sender's server returns 200, rfc8058_2xx increments and ok=True."""
    import json as _json
    from medusa.audit import AuditLog
    from medusa.config import MedusaConfig
    from medusa.gateway import Gateway
    from medusa.idempotency import IdempotencyCache
    from medusa.runs.writer import RunWriter

    cfg = MedusaConfig()
    import tempfile
    tmp = tempfile.mkdtemp()
    cfg.paths.state_dir = tmp
    audit = AuditLog(f"{tmp}/audit.jsonl")
    idem = IdempotencyCache(f"{tmp}/idem.db")
    shim = MagicMock()

    def call_tool(name, args):
        if name == "list_messages":
            return {
                "is_error": False,
                "content": [{
                    "text": _json.dumps({
                        "messages": [{
                            "id": "m1", "from": "n@v.com", "subject": "x",
                            "snippet": "?",
                            "list_unsubscribe": "<https://v.co/u>",
                            "list_unsubscribe_post": "List-Unsubscribe=One-Click",
                        }],
                        "next_page_token": None,
                    })
                }],
            }
        if name == "move_to_label":
            return {"is_error": False, "content": [{"text": "{}"}]}
        if name == "trigger_rfc8058_post":
            return {
                "is_error": False,
                "content": [{"text": _json.dumps({"status_code": 200, "uri": args["uri"]})}],
            }
        return {"is_error": False, "content": [{"text": "{}"}]}

    shim.call_tool.side_effect = call_tool
    gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
    rw = RunWriter(state_dir=tmp)
    slm = MagicMock()
    big = MagicMock()
    big.complete.side_effect = [
        _json.dumps({"strategy": "f", "scan_pages": 1, "page_size": 10,
                     "classify_batch": 25, "stop_conditions": []}),
        _json.dumps({"approved": ["m1"], "rejected": []}),
        _json.dumps({"user_report": "ok", "system_reflection": "ok"}),
    ]
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(
            commit=True, rfc8058=True, auto_confirm=True
        ),
    )
    orch.run()
    assert orch._stats["rfc8058_posted"] == 1
    assert orch._stats["rfc8058_2xx"] == 1
    assert orch._stats["rfc8058_failed"] == 0


def test_rfc8058_500_counted_as_failed():
    """When the sender's server returns 500, ok=False and rfc8058_failed increments."""
    import json as _json
    from medusa.audit import AuditLog
    from medusa.config import MedusaConfig
    from medusa.gateway import Gateway
    from medusa.idempotency import IdempotencyCache
    from medusa.runs.writer import RunWriter

    cfg = MedusaConfig()
    import tempfile
    tmp = tempfile.mkdtemp()
    cfg.paths.state_dir = tmp
    audit = AuditLog(f"{tmp}/audit.jsonl")
    idem = IdempotencyCache(f"{tmp}/idem.db")
    shim = MagicMock()

    def call_tool(name, args):
        if name == "list_messages":
            return {
                "is_error": False,
                "content": [{
                    "text": _json.dumps({
                        "messages": [{
                            "id": "m1", "from": "n@v.com", "subject": "x",
                            "snippet": "?",
                            "list_unsubscribe": "<https://v.co/u>",
                            "list_unsubscribe_post": "List-Unsubscribe=One-Click",
                        }],
                        "next_page_token": None,
                    })
                }],
            }
        if name == "move_to_label":
            return {"is_error": False, "content": [{"text": "{}"}]}
        if name == "trigger_rfc8058_post":
            return {
                "is_error": False,
                "content": [{"text": _json.dumps({"status_code": 500, "uri": args["uri"]})}],
            }
        return {"is_error": False, "content": [{"text": "{}"}]}

    shim.call_tool.side_effect = call_tool
    gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
    rw = RunWriter(state_dir=tmp)
    slm = MagicMock()
    big = MagicMock()
    big.complete.side_effect = [
        _json.dumps({"strategy": "f", "scan_pages": 1, "page_size": 10,
                     "classify_batch": 25, "stop_conditions": []}),
        _json.dumps({"approved": ["m1"], "rejected": []}),
        _json.dumps({"user_report": "ok", "system_reflection": "ok"}),
    ]
    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(
            commit=True, rfc8058=True, auto_confirm=True
        ),
    )
    orch.run()
    assert orch._stats["rfc8058_posted"] == 1
    assert orch._stats["rfc8058_2xx"] == 0
    assert orch._stats["rfc8058_failed"] == 1
