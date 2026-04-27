"""Gmail OAuth + key management."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Static

from medusa.vault import Vault, VaultError, generate_key


class AuthScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("[b]Authentication[/b]"),
            Static(id="auth-status"),
            Button("Generate MEDUSA_KEY (Fernet)", id="btn-keygen"),
            Button("Browser OAuth (Gmail)", id="btn-oauth", variant="primary"),
            Static(
                "[dim]OAuth opens a browser tab; sign in to your Google account "
                "and grant gmail.modify access. Your tokens are stored encrypted "
                "with MEDUSA_KEY.[/dim]"
            ),
            id="auth-root",
        )
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_status()

    def _refresh_status(self) -> None:
        cfg = self.app.medusa_config
        vault_path = Path(cfg.paths.state_dir) / "credentials.json"
        key = bool(os.environ.get("MEDUSA_KEY"))
        token = None
        try:
            token = Vault(vault_path).load() if key else None
        except VaultError as e:
            self.query_one("#auth-status", Static).update(
                f"[red]MEDUSA_KEY set but vault unreadable: {e}[/red]"
            )
            return
        line_key = "[green]✓[/green]" if key else "[red]✗[/red] missing"
        line_tok = "[green]✓[/green]" if token else "[red]✗[/red] not authorised"
        self.query_one("#auth-status", Static).update(
            f"MEDUSA_KEY:    {line_key}\n"
            f"Gmail token:   {line_tok}\n"
            f"Vault path:    {vault_path}"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-keygen":
            key = generate_key()
            self.query_one("#auth-status", Static).update(
                f"[b]Generated key[/b] -- add to your .env, then restart Medusa:\n\n"
                f"  MEDUSA_KEY={key}\n"
            )
        elif event.button.id == "btn-oauth":
            asyncio.create_task(self._do_oauth())

    async def _do_oauth(self) -> None:
        cid = os.environ.get("GMAIL_OAUTH_CLIENT_ID")
        csec = os.environ.get("GMAIL_OAUTH_CLIENT_SECRET")
        if not cid or not csec:
            self.query_one("#auth-status", Static).update(
                "[red]GMAIL_OAUTH_CLIENT_ID / SECRET missing in environment.[/red]"
            )
            return
        if not os.environ.get("MEDUSA_KEY"):
            self.query_one("#auth-status", Static).update(
                "[red]MEDUSA_KEY missing -- generate one above and add to .env.[/red]"
            )
            return
        self.query_one("#auth-status", Static).update(
            "[yellow]Opening browser… complete consent in the popped tab.[/yellow]"
        )
        from medusa.mcp_servers.gmail.oauth import run_browser_consent_flow

        loop = asyncio.get_running_loop()
        try:
            token = await loop.run_in_executor(
                None, run_browser_consent_flow, cid, csec
            )
        except Exception as e:
            self.query_one("#auth-status", Static).update(
                f"[red]OAuth failed: {e}[/red]"
            )
            return
        cfg = self.app.medusa_config
        vault_path = Path(cfg.paths.state_dir) / "credentials.json"
        try:
            Vault(vault_path).store(token)
        except Exception as e:
            self.query_one("#auth-status", Static).update(
                f"[red]Vault write failed: {e}[/red]"
            )
            return
        self._refresh_status()
