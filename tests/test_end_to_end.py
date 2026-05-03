"""End-to-end smoke test: full stack with externals stubbed via the gateway's shim client."""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet

from medusa.audit import AuditLog
from medusa.config import load_config
from medusa.gateway import Gateway
from medusa.idempotency import IdempotencyCache
from medusa.orchestrator import Orchestrator, OrchestratorOptions
from medusa.runs.writer import RunWriter
from medusa.vault import Vault


def test_dry_run_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDUSA_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub")
    monkeypatch.chdir(tmp_path)

    state_dir = tmp_path / "state"
    # TOML literal strings (single-quoted) don't interpret backslashes, making
    # Windows paths safe to embed directly without escaping.
    (tmp_path / "medusa.toml").write_text(
        f"[paths]\nstate_dir = '{state_dir}'\n"
        "[caps]\nmax_writes_per_run = 5\n"
    )

    Vault(state_dir / "credentials.json").store({
        "access_token": "stub",
        "refresh_token": "stub",
        "client_id": "stub-cid",
        "client_secret": "stub-csec",
    })

    cfg = load_config()

    shim = MagicMock()
    shim.call_tool.side_effect = [
        # estimate probe
        {
            "is_error": False,
            "content": [{
                "text": json.dumps({
                    "messages": [{
                        "id": "m0",
                        "from": "x@y.com",
                        "subject": "s",
                        "snippet": "snip",
                        "list_unsubscribe": None,
                        "list_unsubscribe_post": None,
                    }],
                    "next_page_token": None,
                })
            }],
        },
        # main scan
        {
            "is_error": False,
            "content": [{
                "text": json.dumps({
                    "messages": [{
                        "id": "m1",
                        "from": "newsletter@v.com",
                        "subject": "weekly",
                        "snippet": "...",
                        "list_unsubscribe": "<https://v.com/u>",
                        "list_unsubscribe_post": None,
                    }],
                    "next_page_token": None,
                })
            }],
        },
    ]

    audit = AuditLog(state_dir / "audit.jsonl")
    idem = IdempotencyCache(state_dir / "idem.db")
    rw = RunWriter(state_dir=state_dir)
    gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)

    slm = MagicMock()
    slm.classify.return_value = '{"verdict": "keep", "confidence": 0.9, "reason": "ok"}'

    big = MagicMock()
    big.complete.side_effect = [
        json.dumps({
            "strategy": "x", "scan_pages": 1, "page_size": 50,
            "classify_batch": 25, "stop_conditions": ["scanned_all"],
        }),
        json.dumps({"approved": ["m1"], "rejected": []}),
    ]

    orch = Orchestrator(
        config=cfg, gateway=gw, writer=rw, slm=slm, big_llm=big,
        options=OrchestratorOptions(commit=False),
    )
    orch.run()

    move_calls = [c for c in shim.call_tool.call_args_list if c.args[0] == "move_to_label"]
    assert move_calls == []
    assert (rw.run_dir / "report.md").exists()
    assert (rw.run_dir / "plan.json").exists()
    assert "Would move" in (rw.run_dir / "report.md").read_text()
