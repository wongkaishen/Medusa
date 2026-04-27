"""Review approved candidates and pick the subset to commit."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.coordinate import Coordinate
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static


class ReviewScreen(Screen):
    BINDINGS = [
        Binding("space", "toggle", "Toggle"),
        Binding("a", "select_all", "All"),
        Binding("n", "select_none", "None"),
        Binding("c", "commit", "Commit selected", show=True),
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(self, validation, queue, *, write_cap: int):
        super().__init__()
        self._validation = validation
        self._queue = {row.id: row for row in queue}
        self._approved_ids: list[str] = list(validation.approved)
        self._selected: set[str] = set(self._approved_ids)
        self._write_cap = write_cap
        self._check_col = None  # ColumnKey -- captured on mount

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static(
                f"[b]Review[/b]  approved {len(self._approved_ids)} · "
                f"selected [b]{len(self._selected)}[/b] · write_cap {self._write_cap}",
                id="review-status",
            ),
            DataTable(id="review-table", cursor_type="row", zebra_stripes=True),
            Static(
                "[dim]space=toggle  a=all  n=none  c=commit  esc=cancel[/dim]",
                id="review-help",
            ),
            id="review-root",
        )
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#review-table", DataTable)
        col_keys = table.add_columns("✓", "sender", "subject", "unsub", "conf")
        self._check_col = col_keys[0]
        for mid in self._approved_ids:
            row = self._queue.get(mid)
            sender = row.sender if row else "-"
            subject = row.subject if row else "-"
            unsub = row.header_unsub if row else "-"
            conf = (
                f"{row.slm_confidence:.2f}"
                if row and row.slm_confidence is not None else "-"
            )
            table.add_row(
                "✓",
                _trim(sender, 36),
                _trim(subject, 60),
                unsub,
                conf,
                key=mid,
            )
        self._refresh_status()
        table.focus()

    def _refresh_status(self) -> None:
        n = len(self._selected)
        warn = ""
        if n > self._write_cap:
            warn = (
                f"  [yellow]⚠ exceeds write_cap; only first {self._write_cap}"
                f" will be moved this run[/yellow]"
            )
        self.query_one("#review-status", Static).update(
            f"[b]Review[/b]  approved {len(self._approved_ids)} · "
            f"selected [b]{n}[/b] · write_cap {self._write_cap}{warn}"
        )

    def action_toggle(self) -> None:
        table = self.query_one("#review-table", DataTable)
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
        table = self.query_one("#review-table", DataTable)
        for mid in self._approved_ids:
            self._selected.add(mid)
            self._set_check(table, mid, "✓")
        self._refresh_status()

    def action_select_none(self) -> None:
        table = self.query_one("#review-table", DataTable)
        self._selected.clear()
        for mid in self._approved_ids:
            self._set_check(table, mid, "")
        self._refresh_status()

    def _set_check(self, table: DataTable, row_key, value: str) -> None:
        if self._check_col is None:
            return
        try:
            table.update_cell(row_key, self._check_col, value)
        except Exception:
            pass

    def action_commit(self) -> None:
        # preserve original approved-list order
        ids = [m for m in self._approved_ids if m in self._selected]
        self.app.submit_selection(ids)

    def action_cancel(self) -> None:
        self.app.submit_selection([])


def _trim(s: str, n: int) -> str:
    if not s:
        return ""
    return s if len(s) <= n else s[: n - 1] + "…"
