"""Gmail REST API wrappers -- used by the MCP shim."""
from __future__ import annotations

import base64
import binascii
import re
from html.parser import HTMLParser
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


_BODY_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)]}>\""


class _UnsubLinkFinder(HTMLParser):
    """Walk HTML, capture the first <a href> whose anchor text or href contains 'unsubscribe'."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: str | None = None
        self._current_href: str | None = None
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.found is not None or tag.lower() != "a":
            return
        href = next((v for k, v in attrs if k.lower() == "href" and v), None)
        if not href:
            return
        self._current_href = href
        self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._current_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.found is not None or tag.lower() != "a" or self._current_href is None:
            return
        text = "".join(self._current_text)
        href = self._current_href
        if "unsubscribe" in text.lower() or "unsubscribe" in href.lower():
            self.found = href
        self._current_href = None
        self._current_text = []


def _decode_body(part: dict) -> str:
    raw = part.get("body", {}).get("data") or ""
    if not raw:
        return ""
    try:
        return base64.urlsafe_b64decode(raw + "===").decode("utf-8", errors="replace")
    except (binascii.Error, ValueError):
        return ""


def _walk_parts(payload: dict, mime_prefix: str) -> list[dict]:
    """Recursively collect parts whose mimeType starts with `mime_prefix`."""
    out: list[dict] = []
    if payload.get("mimeType", "").startswith(mime_prefix):
        out.append(payload)
    for sub in payload.get("parts", []) or []:
        out.extend(_walk_parts(sub, mime_prefix))
    return out


def _strip_trailing_punct(uri: str) -> str:
    while uri and uri[-1] in _TRAILING_PUNCT:
        uri = uri[:-1]
    return uri


def extract_body_unsubscribe_uri(message_full: dict) -> str | None:
    """Return the first https?:// unsubscribe URL found in the message body, or None.

    Strategy:
      1. Walk all text/html parts; parse and return the first <a href> whose
         anchor text or href contains 'unsubscribe' (case-insensitive).
      2. If nothing in HTML, fall back to a regex over text/plain parts for any
         http(s) URL containing 'unsubscribe'.

    Returns None on missing/empty payload, decode failure, or no match.
    """
    payload = message_full.get("payload") if isinstance(message_full, dict) else None
    if not isinstance(payload, dict):
        return None

    for html_part in _walk_parts(payload, "text/html"):
        body = _decode_body(html_part)
        if not body:
            continue
        finder = _UnsubLinkFinder()
        try:
            finder.feed(body)
            finder.close()
        except Exception:  # noqa: BLE001 - HTMLParser may raise on weird input
            continue
        if finder.found:
            uri = _strip_trailing_punct(finder.found.strip())
            if uri.lower().startswith(("http://", "https://")):
                return uri

    for text_part in _walk_parts(payload, "text/plain"):
        body = _decode_body(text_part)
        if not body:
            continue
        for match in _BODY_URL_RE.finditer(body):
            uri = _strip_trailing_punct(match.group(0))
            if "unsubscribe" in uri.lower():
                return uri

    return None
