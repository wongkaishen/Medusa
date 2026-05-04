"""Background worker that runs the Orchestrator off the UI thread.

The orchestrator is fully synchronous, but Textual is async. This module bridges
the two by:
  * running the orchestrator in a daemon thread
  * forwarding stage callbacks into an asyncio.Queue the UI consumes
  * supplying a blocking `select_for_commit` round-trip via threading primitives
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from medusa.audit import AuditLog
from medusa.config import MedusaConfig
from medusa.gateway import Gateway
from medusa.idempotency import IdempotencyCache
from medusa.models.factory import get_big_llm, get_slm
from medusa.orchestrator import Orchestrator, OrchestratorOptions, StageReporter
from medusa.runs.writer import RunWriter
from medusa.shim_client import ShimClient
from medusa.tui.events import (
    BrowserLogEvent,
    ClassificationEvent,
    CommitResultEvent,
    LogEvent,
    PlanEvent,
    RunCompleteEvent,
    RunErrorEvent,
    ScanProgressEvent,
    ValidationBatchEvent,
    ValidationCompleteEvent,
)
from medusa.vault import Vault


@dataclass
class RunRequest:
    window: str
    commit: bool
    rfc8058: bool
    action: str = "label"  # "label" or "trash"


class _QueueReporter(StageReporter):
    """StageReporter that pushes events onto an asyncio queue (thread-safe)."""

    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue):
        self._loop = loop
        self._queue = queue

    def _put(self, event: Any) -> None:
        # call_soon_threadsafe + put_nowait keeps this off the worker's hot path
        self._loop.call_soon_threadsafe(self._queue.put_nowait, event)

    def on_plan(self, plan):
        self._put(PlanEvent(plan=plan))

    def on_scan_progress(self, scanned):
        self._put(ScanProgressEvent(scanned=scanned))

    def on_classification(self, *, msg_id, stage, bucket, verdict, confidence):
        self._put(ClassificationEvent(
            msg_id=msg_id, stage=stage, bucket=bucket,
            verdict=verdict, confidence=confidence,
        ))

    def on_validation_batch(self, *, batch_index, batch_count, approved, rejected, parsed):
        self._put(ValidationBatchEvent(
            batch_index=batch_index, batch_count=batch_count,
            approved=approved, rejected=rejected, parsed=parsed,
        ))

    def on_validation_complete(self, validation, queue):
        self._put(ValidationCompleteEvent(validation=validation, queue=queue))

    def on_commit_result(self, *, msg_id, ok, reason):
        self._put(CommitResultEvent(msg_id=msg_id, ok=ok, reason=reason))

    def on_browser_log(self, *, msg_id, text):
        self._put(BrowserLogEvent(msg_id=msg_id, text=text))

    def on_run_complete(self, stats):
        self._put(RunCompleteEvent(stats=stats))


class _TuiOrchestrator(Orchestrator):
    """Orchestrator subclass that yields control to the TUI for commit selection."""

    def __init__(self, *args, selection_gate: "SelectionGate", **kwargs):
        super().__init__(*args, **kwargs)
        self._gate = selection_gate

    def _select_for_commit(self, approved, queue):
        if self.options.auto_confirm:
            return list(approved)
        # Block here until the UI thread sets a result.
        return self._gate.wait_for_selection(approved, queue)


class SelectionGate:
    """Threading rendezvous: worker waits for the UI to provide a selected id list."""

    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue):
        self._event = threading.Event()
        self._result: list[str] = []
        self._loop = loop
        self._queue = queue

    def wait_for_selection(self, approved, queue) -> list[str]:
        # The TUI sees ValidationCompleteEvent and shows the review screen;
        # when the user presses commit/cancel the app calls submit_selection().
        self._event.wait()
        return self._result

    def submit_selection(self, ids: list[str]) -> None:
        self._result = list(ids)
        self._event.set()

    def cancel(self) -> None:
        self._result = []
        self._event.set()


class WorkerThread:
    """Spawns Gmail MCP shim + orchestrator off the UI thread."""

    def __init__(
        self,
        *,
        config: MedusaConfig,
        request: RunRequest,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue,
        gate: SelectionGate,
    ):
        self.config = config
        self.request = request
        self.loop = loop
        self.queue = queue
        self.gate = gate
        self._thread: threading.Thread | None = None
        self.run_dir: Path | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _put(self, event: Any) -> None:
        self.loop.call_soon_threadsafe(self.queue.put_nowait, event)

    def _run(self) -> None:
        cfg = self.config
        cfg.scan.window = self.request.window
        state_dir = Path(cfg.paths.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)

        vault_path = state_dir / "credentials.json"
        try:
            token = Vault(vault_path).load()
        except Exception as e:
            self._put(RunErrorEvent(error=f"vault: {e}"))
            self._put(RunCompleteEvent(stats={}))
            return
        if token is None:
            self._put(RunErrorEvent(
                error="No Gmail credentials. Use the Gmail Auth screen first."
            ))
            self._put(RunCompleteEvent(stats={}))
            return

        audit = AuditLog(state_dir / "audit.jsonl")
        idem = IdempotencyCache(state_dir / "idempotency.db")
        rw = RunWriter(state_dir=state_dir)
        self.run_dir = rw.run_dir
        self._put(LogEvent(text=f"run_id={rw.run_id}"))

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
        shim = ShimClient(
            [sys.executable, "-m", "medusa.mcp_servers.gmail.server"],
            env=shim_env,
            stderr_path=rw.run_dir / "gmail-mcp.log",
        )
        try:
            shim.start()
        except Exception as e:
            self._put(RunErrorEvent(error=f"shim startup failed: {e}"))
            self._put(RunCompleteEvent(stats={}))
            return

        try:
            gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
            slm = get_slm(cfg)
            big = get_big_llm(cfg)
            reporter = _QueueReporter(self.loop, self.queue)
            orch = _TuiOrchestrator(
                config=cfg,
                gateway=gw,
                writer=rw,
                slm=slm,
                big_llm=big,
                options=OrchestratorOptions(
                    commit=self.request.commit,
                    rfc8058=self.request.rfc8058,
                    action=self.request.action,
                ),
                reporter=reporter,
                selection_gate=self.gate,
            )
            try:
                orch.run()
            except Exception as e:
                self._put(RunErrorEvent(error=f"{type(e).__name__}: {e}"))
                self._put(RunCompleteEvent(stats=orch._stats))
        finally:
            try:
                shim.stop()
            except Exception:
                pass
