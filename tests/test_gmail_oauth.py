from unittest.mock import MagicMock, patch

import pytest

from medusa.mcp_servers.gmail.oauth import GMAIL_SCOPES, refresh_access_token


def test_scopes_only_modify():
    """Scope MUST be exactly gmail.modify -- no delete, no send."""
    assert GMAIL_SCOPES == ["https://www.googleapis.com/auth/gmail.modify"]


@patch("medusa.mcp_servers.gmail.oauth.Request")
@patch("medusa.mcp_servers.gmail.oauth.Credentials")
def test_refresh_returns_new_token(mock_creds_class, mock_request):
    creds = MagicMock()
    creds.token = "new_access"
    creds.refresh_token = "rotated_refresh"
    creds.token_uri = "https://oauth2.googleapis.com/token"
    creds.expiry.isoformat.return_value = "2026-04-26T15:00:00"
    mock_creds_class.return_value = creds
    out = refresh_access_token({
        "refresh_token": "old_refresh",
        "client_id": "cid",
        "client_secret": "csec",
        "token_uri": "https://oauth2.googleapis.com/token",
    })
    assert out["access_token"] == "new_access"
    assert out["refresh_token"] == "rotated_refresh"
