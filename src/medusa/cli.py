"""Medusa CLI entrypoint."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import click
from dotenv import load_dotenv
from rich.console import Console

# Load .env from CWD before any os.environ.get() runs.
load_dotenv()

from medusa.audit import AuditLog
from medusa.config import load_config
from medusa.gateway import Gateway
from medusa.idempotency import IdempotencyCache
from medusa.models.factory import get_big_llm, get_slm
from medusa.orchestrator import Orchestrator, OrchestratorOptions
from medusa.runs.writer import RunWriter
from medusa.shim_client import ShimClient
from medusa.vault import Vault, VaultError, generate_key


console = Console()


@click.group(invoke_without_command=True)
@click.pass_context
def main(ctx: click.Context) -> None:
    """Medusa -- agentic email pipeline.

    Run with no subcommand to launch the interactive TUI.
    """
    if ctx.invoked_subcommand is None:
        from medusa.tui.app import run as run_tui
        run_tui()


@main.command()
def keygen() -> None:
    """Generate a Fernet key for MEDUSA_KEY."""
    key = generate_key()
    console.print("[green]MEDUSA_KEY generated.[/green] Add to your .env:")
    console.print(f"\n  MEDUSA_KEY={key}\n")


@main.group()
def gmail() -> None:
    """Gmail-related commands."""


@gmail.command("auth")
def gmail_auth() -> None:
    """One-time browser OAuth consent for gmail.modify scope."""
    cid = os.environ.get("GMAIL_OAUTH_CLIENT_ID")
    csec = os.environ.get("GMAIL_OAUTH_CLIENT_SECRET")
    if not cid or not csec:
        console.print("[red]GMAIL_OAUTH_CLIENT_ID / SECRET missing in env[/red]")
        sys.exit(1)
    from medusa.mcp_servers.gmail.oauth import run_browser_consent_flow

    token = run_browser_consent_flow(cid, csec)
    cfg = load_config()
    vault_path = Path(cfg.paths.state_dir) / "credentials.json"
    Vault(vault_path).store(token)
    console.print(f"[green]Credentials stored at {vault_path}[/green]")


@main.group()
def run() -> None:
    """Run a Medusa pipeline."""


@run.command("unsubscribe")
@click.option("--window", default=None, help="Override scan.window (e.g. 30d).")
@click.option("--commit/--no-commit", default=False, help="Actually move messages.")
@click.option(
    "--unsubscribe-rfc8058",
    is_flag=True,
    default=False,
    help="Also POST RFC 8058 one-click unsub where supported.",
)
def run_unsubscribe(window: str | None, commit: bool, unsubscribe_rfc8058: bool) -> None:
    cfg = load_config()
    if window:
        cfg.scan.window = window

    if not os.environ.get("MEDUSA_KEY"):
        console.print("[red]MEDUSA_KEY missing -- run `medusa keygen`[/red]")
        sys.exit(1)

    state_dir = Path(cfg.paths.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)

    vault_path = state_dir / "credentials.json"
    try:
        token = Vault(vault_path).load()
    except VaultError as e:
        console.print(f"[red]Vault error: {e}[/red]")
        sys.exit(1)
    if token is None:
        console.print("[red]No Gmail credentials -- run `medusa gmail auth`[/red]")
        sys.exit(1)

    audit = AuditLog(state_dir / "audit.jsonl")
    idem = IdempotencyCache(state_dir / "idempotency.db")
    rw = RunWriter(state_dir=state_dir)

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
    shim.start()
    try:
        gw = Gateway(shim_client=shim, audit=audit, idempotency=idem)
        slm = get_slm(cfg)
        big = get_big_llm(cfg)

        orch = _CliOrchestrator(
            config=cfg,
            gateway=gw,
            writer=rw,
            slm=slm,
            big_llm=big,
            options=OrchestratorOptions(commit=commit, rfc8058=unsubscribe_rfc8058),
        )
        try:
            orch.run()
        except Exception as e:
            console.print(f"[red]Run failed: {type(e).__name__}: {e}[/red]")
            console.print(
                f"[dim]Artefacts (incl. gmail-mcp.log): {rw.run_dir}[/dim]"
            )
            raise
        _print_report(rw)
    finally:
        shim.stop()


class _CliOrchestrator(Orchestrator):
    """Adds an interactive Y/N prompt."""

    def _confirm(self, n: int) -> bool:
        return click.confirm(f'Move {n} messages to "Unsubscribe"?', default=False)


def _print_report(rw: RunWriter) -> None:
    report_path = rw.run_dir / "report.md"
    if report_path.exists():
        # Use plain stdout for the report body: it contains user-supplied
        # subject/sender strings with characters rich would try to interpret
        # as markup (e.g. `[...]`, escape sequences), which silently eats rows.
        sys.stdout.write("\n" + report_path.read_text() + "\n")
        sys.stdout.flush()
    console.print(f"\n[dim]Run artefacts: {rw.run_dir}[/dim]")
