"""Dump every header on a single Gmail message, both via metadata-filtered
fetch (what Medusa does) and full fetch (what's actually on the wire).

Usage:
    MEDUSA_KEY=... python scripts/inspect_message_headers.py 19dd4079e8356ffb
"""
from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from medusa.config import load_config
from medusa.mcp_servers.gmail.oauth import GMAIL_SCOPES
from medusa.vault import Vault


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: inspect_message_headers.py <message_id>", file=sys.stderr)
        return 2
    mid = sys.argv[1]

    cfg = load_config()
    vault = Vault(Path(cfg.paths.state_dir) / "credentials.json")
    token = vault.load()
    if token is None:
        print("ERROR: no credentials -- run `medusa gmail auth` first", file=sys.stderr)
        return 1

    creds = Credentials(
        token=token["access_token"],
        refresh_token=token.get("refresh_token"),
        token_uri=token.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=token["client_id"],
        client_secret=token["client_secret"],
        scopes=GMAIL_SCOPES,
    )
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)

    print(f"=== Message {mid} ===\n")

    print("--- format=metadata, metadataHeaders=[From,To,Subject,List-Unsubscribe,List-Unsubscribe-Post] (what Medusa fetches) ---")
    meta = svc.users().messages().get(
        userId="me", id=mid,
        format="metadata",
        metadataHeaders=["From", "To", "Subject", "List-Unsubscribe", "List-Unsubscribe-Post"],
    ).execute()
    for h in meta.get("payload", {}).get("headers", []):
        print(f"  {h['name']}: {h['value']}")

    print("\n--- format=full (every header Gmail has) ---")
    full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
    for h in full.get("payload", {}).get("headers", []):
        if h["name"].lower().startswith("list-") or h["name"].lower() in {"from", "subject", "precedence", "auto-submitted", "sender", "reply-to"}:
            print(f"  {h['name']}: {h['value']}")

    print("\n--- All List-* headers (case-insensitive) ---")
    for h in full.get("payload", {}).get("headers", []):
        if h["name"].lower().startswith("list-"):
            print(f"  {h['name']}: {h['value']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
