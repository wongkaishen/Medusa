"""Browse past run artefacts under ~/.medusa/runs/."""
from __future__ import annotations

import json
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static


class PastRunsScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("enter", "open_selected", "Open"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Past runs[/b]"),
            DataTable(id="runs-table", cursor_type="row", zebra_stripes=True),
            Static("[dim]Detail[/dim]", id="run-detail"),
            id="past-root",
        )
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#runs-table", DataTable)
        table.add_columns("run_id", "scanned", "moved", "rejected", "failed")
        runs_dir = Path(self.app.medusa_config.paths.state_dir) / "runs"
        if not runs_dir.exists():
            self.query_one("#run-detail", Static).update(
                f"[dim]No runs found under {runs_dir}[/dim]"
            )
            return
        entries = sorted(runs_dir.iterdir(), reverse=True)
        for entry in entries[:50]:
            stats = self._read_stats(entry)
            table.add_row(
                entry.name,
                str(stats.get("scanned", "?")),
                str(stats.get("moved", "?")),
                str(stats.get("validator_rejected", "?")),
                str(stats.get("failed", "?")),
                key=str(entry),
            )
        table.focus()

    def _read_stats(self, run_dir: Path) -> dict:
        v = run_dir / "validation.json"
        report = run_dir / "report.md"
        stats: dict = {}
        if v.exists():
            try:
                data = json.loads(v.read_text())
                stats["validator_rejected"] = len(data.get("rejected", []))
            except Exception:
                pass
        commits = run_dir / "commits.jsonl"
        if commits.exists():
            moved = failed = 0
            for line in commits.read_text().splitlines():
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("ok"):
                    moved += 1
                elif row.get("reason") != "write_capped":
                    failed += 1
            stats["moved"] = moved
            stats["failed"] = failed
        plan = run_dir / "plan.json"
        if plan.exists():
            try:
                p = json.loads(plan.read_text())
                stats["scanned"] = p.get("scan_pages", "?") and "~"
            except Exception:
                pass
        cls = run_dir / "classifications.jsonl"
        if cls.exists():
            stats["scanned"] = sum(1 for _ in cls.read_text().splitlines())
        return stats

    def on_data_table_row_highlighted(self, event) -> None:
        run_dir = Path(event.row_key.value)
        report = run_dir / "report.md"
        if report.exists():
            text = report.read_text()
            if len(text) > 4000:
                text = text[:4000] + "\n…(truncated)"
            self.query_one("#run-detail", Static).update(text)
        else:
            self.query_one("#run-detail", Static).update(
                f"[dim]{run_dir} (no report.md)[/dim]"
            )

    def action_open_selected(self) -> None:
        # Same as highlight; could shell-open path in future.
        pass
