"""Home screen -- entry menu."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Static


class HomeScreen(Screen):
    BINDINGS = [
        Binding("r", "go_run", "Run"),
        Binding("u", "go_cleanup", "Clean Unsubscribe"),
        Binding("a", "go_auth", "Gmail Auth"),
        Binding("p", "go_past", "Past Runs"),
        Binding("c", "go_config", "Config"),
        Binding("q", "quit", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Container(
            Static(
                "[b]Medusa[/b]\n\n"
                "Hybrid neuro-symbolic Gmail unsubscribe agent.",
                id="home-banner",
            ),
            Vertical(
                Button("Run unsubscribe scan       (r)", id="btn-run", variant="primary"),
                Button("Clean up Unsubscribe label (u)", id="btn-cleanup"),
                Button("Gmail authentication       (a)", id="btn-auth"),
                Button("Past runs                  (p)", id="btn-past"),
                Button("Configuration              (c)", id="btn-config"),
                id="home-menu",
            ),
            id="home-root",
        )
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "btn-run": self.action_go_run()
            case "btn-cleanup": self.action_go_cleanup()
            case "btn-auth": self.action_go_auth()
            case "btn-past": self.action_go_past()
            case "btn-config": self.action_go_config()

    def action_go_run(self) -> None:
        self.app.push_screen("run_config")

    def action_go_cleanup(self) -> None:
        # Fresh instance each visit -- starts shim on mount, stops on back.
        from medusa.tui.screens.cleanup import CleanupScreen
        self.app.push_screen(CleanupScreen())

    def action_go_auth(self) -> None:
        self.app.push_screen("auth")

    def action_go_past(self) -> None:
        self.app.push_screen("past_runs")

    def action_go_config(self) -> None:
        self.app.push_screen("config_view")

    def action_quit(self) -> None:
        self.app.exit()
