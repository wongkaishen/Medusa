import base64
from unittest.mock import MagicMock, patch

import pytest

from medusa.mcp_servers.gmail.tools import (
    extract_body_unsubscribe_uri,
    extract_list_unsubscribe_post_uri,
    list_messages_impl,
    move_to_label_impl,
    trigger_rfc8058_post_impl,
)


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


@patch("medusa.mcp_servers.gmail.tools.build")
def test_list_messages_returns_metadata(mock_build):
    svc = mock_build.return_value
    svc.users.return_value.messages.return_value.list.return_value.execute.return_value = {
        "messages": [{"id": "m1", "threadId": "t1"}],
        "nextPageToken": None,
    }
    svc.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "m1",
        "threadId": "t1",
        "snippet": "snip",
        "payload": {
            "headers": [
                {"name": "From", "value": "a@b.com"},
                {"name": "Subject", "value": "S"},
            ]
        },
    }
    creds = MagicMock()
    out = list_messages_impl(creds, query="newer_than:1d", page_size=10)
    assert len(out["messages"]) == 1
    assert out["messages"][0]["id"] == "m1"
    assert out["messages"][0]["from"] == "a@b.com"


@patch("medusa.mcp_servers.gmail.tools.build")
def test_move_to_label_creates_label_if_missing(mock_build):
    svc = mock_build.return_value
    svc.users.return_value.labels.return_value.list.return_value.execute.return_value = {
        "labels": []
    }
    svc.users.return_value.labels.return_value.create.return_value.execute.return_value = {
        "id": "Label_1",
        "name": "Unsubscribe",
    }
    svc.users.return_value.messages.return_value.modify.return_value.execute.return_value = {
        "id": "m1",
        "labelIds": ["Label_1"],
    }
    creds = MagicMock()
    out = move_to_label_impl(creds, message_id="m1", label="Unsubscribe")
    assert out["label_id"] == "Label_1"


def test_extract_list_unsubscribe_post_uri():
    headers = [
        {"name": "List-Unsubscribe", "value": "<https://vendor.com/u/abc>, <mailto:a@b>"},
        {"name": "List-Unsubscribe-Post", "value": "List-Unsubscribe=One-Click"},
    ]
    uri = extract_list_unsubscribe_post_uri(headers)
    assert uri == "https://vendor.com/u/abc"


def test_extract_returns_none_without_post_header():
    headers = [
        {"name": "List-Unsubscribe", "value": "<https://x/u>"},
    ]
    assert extract_list_unsubscribe_post_uri(headers) is None


@patch("medusa.mcp_servers.gmail.tools.requests.post")
def test_rfc8058_post_sends_form_data(mock_post):
    mock_post.return_value.status_code = 200
    out = trigger_rfc8058_post_impl(uri="https://vendor.com/u/abc")
    args, kwargs = mock_post.call_args
    assert kwargs["data"] == {"List-Unsubscribe": "One-Click"}
    assert out["status_code"] == 200


# --- extract_body_unsubscribe_uri ---


def test_body_unsub_html_anchor_text():
    html = '<html><body><a href="https://x.com/u/abc">Click here to unsubscribe</a></body></html>'
    msg = {"payload": {"mimeType": "text/html", "body": {"data": _b64(html)}}}
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/u/abc"


def test_body_unsub_html_href_contains_unsubscribe():
    html = '<a href="https://x.com/unsubscribe?id=42">Manage</a>'
    msg = {"payload": {"mimeType": "text/html", "body": {"data": _b64(html)}}}
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/unsubscribe?id=42"


def test_body_unsub_plaintext_fallback():
    text = "To unsubscribe, visit https://x.com/unsubscribe/abc here."
    msg = {"payload": {"mimeType": "text/plain", "body": {"data": _b64(text)}}}
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/unsubscribe/abc"


def test_body_unsub_multipart_walks_parts():
    html = '<a href="https://x.com/u">unsubscribe</a>'
    msg = {
        "payload": {
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("hello")}},
                {"mimeType": "text/html", "body": {"data": _b64(html)}},
            ],
        }
    }
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/u"


def test_body_unsub_returns_none_when_no_link():
    html = "<html><body>Hi there, no opt-out here.</body></html>"
    msg = {"payload": {"mimeType": "text/html", "body": {"data": _b64(html)}}}
    assert extract_body_unsubscribe_uri(msg) is None


def test_body_unsub_returns_none_on_missing_payload():
    assert extract_body_unsubscribe_uri({}) is None
    assert extract_body_unsubscribe_uri({"payload": None}) is None


def test_body_unsub_strips_trailing_punctuation():
    text = "See https://x.com/unsubscribe."
    msg = {"payload": {"mimeType": "text/plain", "body": {"data": _b64(text)}}}
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/unsubscribe"


def test_body_unsub_takes_first_match():
    html = (
        '<a href="https://x.com/first/unsubscribe">unsubscribe</a>'
        '<a href="https://x.com/second/unsubscribe">unsubscribe</a>'
    )
    msg = {"payload": {"mimeType": "text/html", "body": {"data": _b64(html)}}}
    assert extract_body_unsubscribe_uri(msg) == "https://x.com/first/unsubscribe"


def test_body_unsub_ignores_non_http_schemes():
    """mailto:unsubscribe@... shouldn't be returned -- we only handle web links here."""
    html = '<a href="mailto:unsubscribe@x.com">unsubscribe</a>'
    msg = {"payload": {"mimeType": "text/html", "body": {"data": _b64(html)}}}
    assert extract_body_unsubscribe_uri(msg) is None
