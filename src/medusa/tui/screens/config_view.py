"""Read-only view of the active medusa.toml configuration."""
from __future__ import annotations

import json
from dataclasses import asdict

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Static


class ConfigViewScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Active configuration[/b]"),
            Static(
                "[dim]Edit medusa.toml in the project root and restart Medusa "
                "to change these values.[/dim]"
            ),
            Static(id="config-body"),
            id="config-root",
        )
        yield Footer()

    def on_mount(self) -> None:
        cfg = self.app.medusa_config
        # MedusaConfig is a Pydantic model; its model_dump gives a clean dict.
        try:
            data = cfg.model_dump(mode="json")
        except Exception:
            data = asdict(cfg)
        self.query_one("#config-body", Static).update(
            f"```json\n{json.dumps(data, indent=2, default=str)}\n```"
        )
