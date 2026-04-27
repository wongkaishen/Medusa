"""Clean up the Unsubscribe label -- multi-select, then trash selected.

Safety story: every message in the Unsubscribe label has already passed
heuristic + SLM + Big-LLM validator + the user's review when it was archived.
This screen lets the user do a *second* human-in-the-loop pass to actually
move them to Trash. Trashing is reversible until Gmail's auto-purge (~30 days).
"""
from __future__ import annotations

import asyncio

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.coordinate import Coordinate
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Static

from medusa.tui.cleanup import CleanupError, CleanupMessage, CleanupSession, run_in_executor


class _ConfirmTrashModal(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "yes", "Yes"),
        Binding("n", "no", "No"),
        Binding("escape", "no", "No"),
    ]

    def __init__(self, count: int):
        super().__init__()
        self._count = count

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static(
                f"[b yellow]Trash {self._count} "
                f"message{'s' if self._count != 1 else ''}?[/b yellow]",
                id="confirm-title",
            ),
            Static(
                "These messages move to Gmail [b]Trash[/b] and Gmail auto-deletes "
                "them in ~30 days. You can restore from Trash before then.",
                id="confirm-body",
            ),
            Horizontal(
                Button("Yes, trash them (y)", id="btn-yes", variant="error"),
                Button("No, cancel (n)",      id="btn-no"),
                id="confirm-buttons",
            ),
            id="confirm-modal",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-yes":
            self.action_yes()
        elif event.button.id == "btn-no":
            self.action_no()

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class CleanupScreen(Screen):
    BINDINGS = [
        Binding("escape", "leave", "Back"),
        Binding("space", "toggle", "Toggle"),
        Binding("a", "select_all", "All"),
        Binding("n", "select_none", "None"),
        Binding("r", "reload", "Reload"),
        Binding("t", "trash", "Trash selected"),
    ]

    def __init__(self):
        super().__init__()
        self._session: CleanupSession | None = None
        self._messages: list[CleanupMessage] = []
        self._selected: set[str] = set()
        self._check_col = None
        self._loading = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Clean up Unsubscribe label[/b]", id="cleanup-title"),
            Static("[dim]Loading…[/dim]", id="cleanup-status"),
            DataTable(id="cleanup-table", cursor_type="row", zebra_stripes=True),
            Horizontal(
                Button("Trash selected (t)", id="btn-trash", variant="error"),
                Button("Select all (a)",     id="btn-all"),
                Button("Select none (n)",    id="btn-none"),
                Button("Reload (r)",         id="btn-reload"),
                Button("Back (esc)",         id="btn-back"),
                id="cleanup-buttons",
            ),
            Static(
                "[dim]space=toggle row · t=trash selected · a=all · n=none · "
                "r=reload · esc=back[/dim]",
                id="cleanup-help",
            ),
            id="cleanup-root",
        )
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "btn-trash":  self.action_trash()
            case "btn-all":    self.action_select_all()
            case "btn-none":   self.action_select_none()
            case "btn-reload": self.action_reload()
            case "btn-back":   self.action_leave()

    def on_mount(self) -> None:
        table = self.query_one("#cleanup-table", DataTable)
        col_keys = table.add_columns("✓", "sender", "subject", "snippet")
        self._check_col = col_keys[0]
        asyncio.create_task(self._start_session_and_load())

    async def _start_session_and_load(self) -> None:
        status = self.query_one("#cleanup-status", Static)
        self._session = CleanupSession(self.app.medusa_config)
        try:
            await run_in_executor(self._session.start)
        except CleanupError as e:
            status.update(f"[red]Cleanup setup failed: {e}[/red]")
            return
        except Exception as e:
            status.update(
                f"[red]Cleanup setup failed: {type(e).__name__}: {e}[/red]"
            )
            return
        await self._reload()

    async def _reload(self) -> None:
        status = self.query_one("#cleanup-status", Static)
        if not self._session:
            status.update("[red]Session not started.[/red]")
            return
        if self._loading:
            return
        self._loading = True
        self._messages = []
        self._selected.clear()
        table = self.query_one("#cleanup-table", DataTable)
        table.clear()
        page_token: str | None = None
        total = 0
        while True:
            status.update(f"[dim]Loading… {total} so far[/dim]")
            try:
                page, page_token = await run_in_executor(
                    self._session.fetch_label_page, page_token
                )
            except CleanupError as e:
                status.update(f"[red]Load failed: {e}[/red]")
                self._loading = False
                return
            except Exception as e:
                status.update(
                    f"[red]Load failed: {type(e).__name__}: {e}[/red]"
                )
                self._loading = False
                return
            for m in page:
                self._messages.append(m)
                self._selected.add(m.id)
                table.add_row(
                    "✓",
                    _trim(m.sender, 36),
                    _trim(m.subject, 60),
                    _trim(m.snippet, 60),
                    key=m.id,
                )
            total = len(self._messages)
            if not page_token:
                break
        self._loading = False
        if not self._messages:
            cap = self.app.medusa_config.caps.max_writes_per_run
            status.update(
                "[yellow]No messages found in the [b]Unsubscribe[/b] label.[/yellow]\n"
                f"[dim]Run an unsubscribe scan first (Home → r), or check the label name "
                f"in Gmail. write_cap={cap}.[/dim]"
            )
            return
        self._refresh_status()
        table.focus()

    def _refresh_status(self) -> None:
        n = len(self._selected)
        cap = self.app.medusa_config.caps.max_writes_per_run
        warn = ""
        if n > cap:
            warn = (
                f"  [yellow]⚠ exceeds write_cap ({cap}); only first {cap} "
                f"will be trashed this run[/yellow]"
            )
        self.query_one("#cleanup-status", Static).update(
            f"In Unsubscribe: [b]{len(self._messages)}[/b] · "
            f"selected [b]{n}[/b] · write_cap {cap}{warn}"
        )

    # ----- actions -----

    def action_toggle(self) -> None:
        table = self.query_one("#cleanup-table", DataTable)
        try:
            row_key, _ = table.coordinate_to_cell_key(
                Coordinate(table.cursor_row, 0)
            )
        except Exception:
            return
        mid = row_key.value
        if mid in self._selected:
            self._selected.discard(mid)
            self._set_check(table, row_key, "")
        else:
            self._selected.add(mid)
            self._set_check(table, row_key, "✓")
        self._refresh_status()

    def action_select_all(self) -> None:
        table = self.query_one("#cleanup-table", DataTable)
        for m in self._messages:
            self._selected.add(m.id)
            self._set_check(table, m.id, "✓")
        self._refresh_status()

    def action_select_none(self) -> None:
        table = self.query_one("#cleanup-table", DataTable)
        self._selected.clear()
        for m in self._messages:
            self._set_check(table, m.id, "")
        self._refresh_status()

    def _set_check(self, table: DataTable, row_key, value: str) -> None:
        if self._check_col is None:
            return
        try:
            table.update_cell(row_key, self._check_col, value)
        except Exception:
            pass

    def action_reload(self) -> None:
        asyncio.create_task(self._reload())

    def action_trash(self) -> None:
        status = self.query_one("#cleanup-status", Static)
        if self._loading:
            status.update("[yellow]Still loading messages — wait or press Reload.[/yellow]")
            return
        if not self._messages:
            status.update("[yellow]Nothing in the Unsubscribe label to trash.[/yellow]")
            return
        if not self._selected:
            status.update(
                "[yellow]No messages selected. Press [b]a[/b] to select all, "
                "or [b]space[/b] on the row you want.[/yellow]"
            )
            return
        ids = [m.id for m in self._messages if m.id in self._selected]
        if not ids:
            return
        # push_screen with a callback works from any context; push_screen_wait
        # requires a Textual worker. Callback-style avoids the NoActiveWorker error.
        self.app.push_screen(
            _ConfirmTrashModal(len(ids)),
            lambda confirmed: self._on_confirm(bool(confirmed), ids),
        )

    def _on_confirm(self, confirmed: bool, ids: list[str]) -> None:
        status = self.query_one("#cleanup-status", Static)
        if not confirmed:
            status.update("[dim]Cancelled — nothing was trashed.[/dim]")
            return
        if not self._session:
            status.update("[red]Session unavailable — go back and re-enter Cleanup.[/red]")
            return
        asyncio.create_task(self._do_trash_safe(ids))

    async def _do_trash_safe(self, ids: list[str]) -> None:
        status = self.query_one("#cleanup-status", Static)
        try:
            await self._trash_loop(ids)
        except Exception as e:
            status.update(f"[red]Trash failed: {type(e).__name__}: {e}[/red]")

    async def _trash_loop(self, ids: list[str]) -> None:
        status = self.query_one("#cleanup-status", Static)
        table = self.query_one("#cleanup-table", DataTable)
        ok_count = 0
        capped_count = 0
        failed_count = 0
        for i, mid in enumerate(ids, start=1):
            status.update(
                f"[dim]Trashing… {i}/{len(ids)} "
                f"(ok {ok_count} · capped {capped_count} · failed {failed_count})[/dim]"
            )
            ok, reason = await run_in_executor(self._session.trash, mid)
            if ok:
                ok_count += 1
                try:
                    table.remove_row(mid)
                except Exception:
                    pass
                self._selected.discard(mid)
                self._messages = [m for m in self._messages if m.id != mid]
            elif reason == "write_capped":
                capped_count += 1
                break
            else:
                failed_count += 1
        cap = self.app.medusa_config.caps.max_writes_per_run
        status.update(
            f"In Unsubscribe: [b]{len(self._messages)}[/b] · "
            f"selected [b]{len(self._selected)}[/b] · write_cap {cap} · "
            f"[green]Trashed {ok_count}[/green]"
            + (f" · [yellow]capped {capped_count}[/yellow]" if capped_count else "")
            + (f" · [red]failed {failed_count}[/red]" if failed_count else "")
        )

    def action_leave(self) -> None:
        # Stop the shim before popping so the subprocess unwinds cleanly.
        if self._session:
            try:
                self._session.stop()
            except Exception:
                pass
            self._session = None
        self.app.pop_screen()


def _trim(s: str, n: int) -> str:
    if not s:
        return ""
    return s if len(s) <= n else s[: n - 1] + "…"
