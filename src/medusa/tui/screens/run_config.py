"""Run configuration -- pick window + dry-run vs commit, then start."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, Static

from medusa.tui.runner import RunRequest


class RunConfigScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("enter", "start", "Start"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Configure run[/b]"),
            Static("Window (e.g. 1d, 7d, 30d):"),
            Input(value=self.app.medusa_config.scan.window, id="window-input"),
            Static(
                "[dim]Approved messages will be moved to the [b]Unsubscribe[/b] label "
                "(archived, fully reversible). To actually trash messages, use the "
                "'Clean up Unsubscribe label' screen on a later, separate pass.[/dim]"
            ),
            Checkbox("Commit (actually perform the move)", id="commit-check"),
            Checkbox("RFC 8058 one-click POST (commit only)", id="rfc-check"),
            Horizontal(
                Button("Start", id="btn-start", variant="primary"),
                Button("Back",  id="btn-back"),
            ),
            id="run-config-root",
        )
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-start":
            self.action_start()
        elif event.button.id == "btn-back":
            self.app.pop_screen()

    def action_start(self) -> None:
        window = self.query_one("#window-input", Input).value.strip() or "30d"
        commit = self.query_one("#commit-check", Checkbox).value
        rfc = self.query_one("#rfc-check", Checkbox).value
        # Run flow always uses the safer "label" action; trashing is a separate
        # explicit step from the Cleanup screen.
        request = RunRequest(
            window=window,
            commit=commit,
            rfc8058=(commit and rfc),
            action="label",
        )
        self.app.start_run(request)
