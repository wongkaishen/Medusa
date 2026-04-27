"""Cleanup session: read messages already in the Unsubscribe label and trash them.

This is intentionally separate from the Orchestrator: cleanup operates on
already-classified messages (everything in the Unsubscribe label has passed the
full pipeline once and the user has already approved the move). No LLMs run --
just Gmail list/trash via the gateway.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from medusa.audit import AuditLog
from medusa.config import MedusaConfig
from medusa.gateway import Gateway, RunState
from medusa.idempotency import IdempotencyCache
from medusa.runs.writer import RunWriter
from medusa.shim_client import ShimClient
from medusa.vault import Vault, VaultError


@dataclass
class CleanupMessage:
    id: str
    sender: str
    subject: str
    snippet: str


class CleanupError(Exception):
    pass


class CleanupSession:
    """Long-lived (per screen) wrapper around the Gmail MCP shim + gateway."""

    def __init__(self, config: MedusaConfig, label: str = "Unsubscribe"):
        self.config = config
        self.label = label
        self._shim: ShimClient | None = None
        self._gateway: Gateway | None = None
        self._run_state: RunState | None = None
        self._writer: RunWriter | None = None

    @property
    def run_dir(self) -> Path | None:
        return self._writer.run_dir if self._writer else None

    def start(self) -> None:
        cfg = self.config
        state_dir = Path(cfg.paths.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        vault_path = state_dir / "credentials.json"
        try:
            token = Vault(vault_path).load()
        except VaultError as e:
            raise CleanupError(f"vault: {e}") from e
        if token is None:
            raise CleanupError(
                "No Gmail credentials. Use the Gmail Auth screen first."
            )

        audit = AuditLog(state_dir / "audit.jsonl")
        idem = IdempotencyCache(state_dir / "idempotency.db")
        self._writer = RunWriter(state_dir=state_dir)
        # cleanup runs are tagged so they're easy to spot in the audit log
        (self._writer.run_dir / "cleanup.txt").write_text(
            f"label={self.label}\n"
        )

        shim_env = {
            "GMAIL_ACCESS_TOKEN": token["access_token"],
            "GMAIL_REFRESH_TOKEN": token.get("refresh_token", ""),
            "GMAIL_OAUTH_CLIENT_ID": token.get(
                "client_id", os.environ.get("GMAIL_OAUTH_CLIENT_ID", "")
            ),
            "GMAIL_OAUTH_CLIENT_SECRET": token.get(
                "client_secret", os.environ.get("GMAIL_OAUTH_CLIENT_SECRET", "")
            ),
        }
        self._shim = ShimClient(
            [sys.executable, "-m", "medusa.mcp_servers.gmail.server"],
            env=shim_env,
            stderr_path=self._writer.run_dir / "gmail-mcp.log",
        )
        self._shim.start()
        self._gateway = Gateway(shim_client=self._shim, audit=audit, idempotency=idem)
        self._run_state = RunState(
            run_id=self._writer.run_id,
            max_writes_per_run=cfg.caps.max_writes_per_run,
        )

    def stop(self) -> None:
        if self._shim:
            try:
                self._shim.stop()
            except Exception:
                pass
            self._shim = None

    # ----- Gmail ops -----

    def fetch_label_page(self, page_token: str | None = None,
                         page_size: int = 100) -> tuple[list[CleanupMessage], str | None]:
        """One page of messages with the configured label, oldest first removed."""
        if not self._gateway or not self._run_state:
            raise CleanupError("session not started")
        # `label:Unsubscribe` matches the Gmail-side label name (case-insensitive in
        # Gmail search). `-in:trash` excludes already-trashed items so we don't show
        # them again on a re-open.
        query = f"label:{self.label} -in:trash"
        args: dict = {"query": query, "page_size": page_size}
        if page_token:
            args["page_token"] = page_token
        out = self._gateway.call("list_messages", args, run_state=self._run_state)
        if out.get("is_error"):
            raise CleanupError(out["content"][0]["text"])
        payload = json.loads(out["content"][0]["text"])
        messages = [
            CleanupMessage(
                id=raw["id"],
                sender=raw.get("from", "") or "",
                subject=raw.get("subject", "") or "",
                snippet=raw.get("snippet", "") or "",
            )
            for raw in payload.get("messages", [])
        ]
        return messages, payload.get("next_page_token")

    def trash(self, message_id: str) -> tuple[bool, str | None]:
        """Returns (ok, error_or_reason). reason='write_capped' for cap hits."""
        if not self._gateway or not self._run_state:
            return False, "session not started"
        try:
            self._gateway.call(
                "trash_message",
                {"message_id": message_id},
                run_state=self._run_state,
            )
            self._writer and self._writer.append_commit({
                "id": message_id, "action": "trash", "ok": True, "source": "cleanup",
            })
            return True, None
        except Exception as e:
            from medusa.gateway import WriteCapExceeded

            reason = "write_capped" if isinstance(e, WriteCapExceeded) else "error"
            self._writer and self._writer.append_commit({
                "id": message_id, "action": "trash", "ok": False,
                "reason": reason, "error": str(e), "source": "cleanup",
            })
            return False, reason


async def run_in_executor(fn, *args, **kwargs):
    """Helper: run blocking session calls off the UI loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: fn(*args, **kwargs))
