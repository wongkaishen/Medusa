"""Live run dashboard -- consumes events from the worker queue."""
from __future__ import annotations

import asyncio
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Log, Static

from medusa.tui.events import (
    BrowserLogEvent,
    ClassificationEvent,
    CommitResultEvent,
    LogEvent,
    PlanEvent,
    RunCompleteEvent,
    RunErrorEvent,
    ScanProgressEvent,
    ValidationCompleteEvent,
)


class DashboardScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_to_home", "Home"),
    ]

    def __init__(self, queue: asyncio.Queue):
        super().__init__()
        self._queue = queue
        self._consumer_task: asyncio.Task | None = None
        self._stats = {
            "scanned": 0, "promo": 0, "keep": 0, "flag": 0,
            "moved": 0, "capped": 0, "failed": 0,
            "rfc8058_2xx": 0, "rfc8058_failed": 0,
        }

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Run in progress[/b]", id="dash-title"),
            Horizontal(
                Static("Plan:     [dim]pending[/dim]", id="row-plan"),
                Static("Scan:     0", id="row-scan"),
            ),
            Horizontal(
                Static("Classify: promo 0 · keep 0 · flag 0", id="row-classify"),
                Static("Validate: [dim]pending[/dim]", id="row-validate"),
            ),
            Static("Commit:   [dim]pending[/dim]", id="row-commit"),
            Static("RFC 8058: [dim]idle[/dim]", id="row-rfc8058"),
            Static("[b]Activity[/b]"),
            Log(id="activity-log", highlight=True),
            id="dash-root",
        )
        yield Footer()

    def on_mount(self) -> None:
        self._consumer_task = asyncio.create_task(self._consume())

    def on_unmount(self) -> None:
        if self._consumer_task:
            self._consumer_task.cancel()

    async def _consume(self) -> None:
        log = self.query_one("#activity-log", Log)
        while True:
            event = await self._queue.get()
            try:
                self._handle(event, log)
            except Exception as e:  # never let UI consumer die
                log.write_line(f"[ui error] {e}")

    def _handle(self, event: Any, log: Log) -> None:
        if isinstance(event, PlanEvent):
            p = event.plan
            self.query_one("#row-plan", Static).update(
                f"Plan:     [green]✓[/green] strategy={p.strategy} "
                f"pages={p.scan_pages}×{p.page_size}"
            )
            log.write_line(f"[plan] {p.strategy} pages={p.scan_pages} size={p.page_size}")
        elif isinstance(event, ScanProgressEvent):
            self._stats["scanned"] = event.scanned
            self.query_one("#row-scan", Static).update(f"Scan:     {event.scanned}")
        elif isinstance(event, ClassificationEvent):
            if event.bucket == "clear_promo":
                self._stats["promo"] += 1
            elif event.verdict == "flag":
                self._stats["flag"] += 1
            elif event.verdict == "keep":
                self._stats["keep"] += 1
            self.query_one("#row-classify", Static).update(
                f"Classify: promo {self._stats['promo']} · "
                f"keep {self._stats['keep']} · flag {self._stats['flag']}"
            )
        elif isinstance(event, ValidationCompleteEvent):
            v = event.validation
            self.query_one("#row-validate", Static).update(
                f"Validate: [green]✓[/green] approved {len(v.approved)} · "
                f"rejected {len(v.rejected)}"
            )
            log.write_line(
                f"[validate] approved={len(v.approved)} rejected={len(v.rejected)}"
            )
            self.app.show_review(event.validation, event.queue)
        elif isinstance(event, CommitResultEvent):
            reason = event.reason or ""
            if reason.startswith("rfc8058"):
                if event.ok:
                    self._stats["rfc8058_2xx"] += 1
                else:
                    self._stats["rfc8058_failed"] += 1
                self.query_one("#row-rfc8058", Static).update(
                    f"RFC 8058: 2xx {self._stats['rfc8058_2xx']} · "
                    f"failed {self._stats['rfc8058_failed']} · last={reason}"
                )
                if not event.ok:
                    log.write_line(f"[rfc8058] {event.msg_id} {reason}")
            else:
                if event.ok:
                    self._stats["moved"] += 1
                elif reason == "write_capped":
                    self._stats["capped"] += 1
                else:
                    self._stats["failed"] += 1
                self.query_one("#row-commit", Static).update(
                    f"Commit:   ok {self._stats['moved']} · "
                    f"capped {self._stats['capped']} · failed {self._stats['failed']}"
                )
        elif isinstance(event, RunCompleteEvent):
            log.write_line("[done] run complete")
            self.query_one("#dash-title", Static).update("[b green]Run complete[/b green]")
        elif isinstance(event, RunErrorEvent):
            log.write_line(f"[error] {event.error}")
            self.query_one("#dash-title", Static).update(
                f"[b red]Run failed:[/b red] {event.error}"
            )
        elif isinstance(event, BrowserLogEvent):
            log.write_line(f"[browser] …{event.msg_id[-6:]} {event.text}")
        elif isinstance(event, LogEvent):
            log.write_line(event.text)
