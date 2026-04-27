"""One-off diagnostic: load saved creds and call Gmail directly to surface the real error."""
from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from medusa.config import load_config
from medusa.mcp_servers.gmail.tools import list_messages_impl
from medusa.mcp_servers.gmail.oauth import GMAIL_SCOPES
from medusa.vault import Vault
from google.oauth2.credentials import Credentials


def main() -> int:
    cfg = load_config()
    vault = Vault(Path(cfg.paths.state_dir) / "credentials.json")
    token = vault.load()
    if token is None:
        print("ERROR: No credentials -- run `medusa gmail auth` first", file=sys.stderr)
        return 1
    print(f"Loaded credentials: client_id={token.get('client_id', '')[:20]}..., "
          f"has_refresh_token={bool(token.get('refresh_token'))}")
    creds = Credentials(
        token=token["access_token"],
        refresh_token=token.get("refresh_token"),
        token_uri=token.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=token["client_id"],
        client_secret=token["client_secret"],
        scopes=GMAIL_SCOPES,
    )
    try:
        out = list_messages_impl(creds, query="newer_than:30d", page_size=3)
        print(f"SUCCESS: Got {len(out['messages'])} messages")
        for m in out["messages"]:
            print(f"  - {m['id']} | {m.get('from', '')[:40]} | {m.get('subject', '')[:60]}")
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        # Print full HttpError details if available
        if hasattr(e, "resp"):
            print(f"  HTTP status: {e.resp.status}", file=sys.stderr)
            print(f"  Body: {e.content.decode('utf-8', errors='replace')[:1000]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
