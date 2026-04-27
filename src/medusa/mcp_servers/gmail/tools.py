"""Gmail REST API wrappers -- used by the MCP shim."""
from __future__ import annotations

import re
from typing import Any

import requests
from googleapiclient.discovery import build


def _service(creds):
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _headers_to_dict(headers: list[dict]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in headers}


def list_messages_impl(
    creds, *, query: str, page_size: int = 50, page_token: str | None = None
) -> dict[str, Any]:
    """List messages and fetch headers + snippet for each (lazy: no body)."""
    svc = _service(creds)
    listing = svc.users().messages().list(
        userId="me", q=query, maxResults=page_size, pageToken=page_token
    ).execute()
    ids = [m["id"] for m in listing.get("messages", [])]
    messages = []
    for mid in ids:
        meta = svc.users().messages().get(
            userId="me", id=mid,
            format="metadata",
            metadataHeaders=["From", "To", "Subject", "List-Unsubscribe", "List-Unsubscribe-Post"],
        ).execute()
        headers = meta.get("payload", {}).get("headers", [])
        h = _headers_to_dict(headers)
        messages.append({
            "id": meta["id"],
            "threadId": meta.get("threadId"),
            "snippet": meta.get("snippet", ""),
            "from": h.get("from", ""),
            "to": h.get("to", ""),
            "subject": h.get("subject", ""),
            "list_unsubscribe": h.get("list-unsubscribe"),
            "list_unsubscribe_post": h.get("list-unsubscribe-post"),
        })
    return {"messages": messages, "next_page_token": listing.get("nextPageToken")}


def get_message_impl(creds, *, message_id: str) -> dict[str, Any]:
    svc = _service(creds)
    msg = svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    return msg


def _ensure_label(svc, name: str) -> str:
    existing = svc.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in existing:
        if lbl.get("name") == name:
            return lbl["id"]
    created = svc.users().labels().create(
        userId="me",
        body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
    ).execute()
    return created["id"]


def move_to_label_impl(creds, *, message_id: str, label: str) -> dict[str, Any]:
    svc = _service(creds)
    label_id = _ensure_label(svc, label)
    svc.users().messages().modify(
        userId="me", id=message_id,
        body={"addLabelIds": [label_id], "removeLabelIds": ["INBOX"]},
    ).execute()
    return {"message_id": message_id, "label": label, "label_id": label_id}


def trash_message_impl(creds, *, message_id: str) -> dict[str, Any]:
    """Move a message to Gmail Trash (reversible, auto-purged after 30 days)."""
    svc = _service(creds)
    svc.users().messages().trash(userId="me", id=message_id).execute()
    return {"message_id": message_id, "action": "trash"}


_URI_RE = re.compile(r"<(https://[^>]+)>")


def extract_list_unsubscribe_post_uri(headers: list[dict]) -> str | None:
    """Extract the HTTPS URI from List-Unsubscribe iff List-Unsubscribe-Post is present."""
    h = _headers_to_dict(headers)
    if "list-unsubscribe-post" not in h:
        return None
    if h["list-unsubscribe-post"].strip() != "List-Unsubscribe=One-Click":
        return None
    raw = h.get("list-unsubscribe", "")
    for match in _URI_RE.findall(raw):
        return match
    return None


def trigger_rfc8058_post_impl(*, uri: str) -> dict[str, Any]:
    """POST `List-Unsubscribe=One-Click` to the URI per RFC 8058."""
    resp = requests.post(uri, data={"List-Unsubscribe": "One-Click"}, timeout=10)
    return {"status_code": resp.status_code, "uri": uri}
