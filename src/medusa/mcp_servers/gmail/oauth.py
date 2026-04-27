"""Gmail OAuth 2.0 helpers -- restricted to gmail.modify scope."""
from __future__ import annotations

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials


GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def refresh_access_token(token_dict: dict) -> dict:
    """Given a token dict with refresh_token + client info, return refreshed access token."""
    creds = Credentials(
        token=token_dict.get("access_token"),
        refresh_token=token_dict["refresh_token"],
        token_uri=token_dict.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=token_dict["client_id"],
        client_secret=token_dict["client_secret"],
        scopes=GMAIL_SCOPES,
    )
    creds.refresh(Request())
    return {
        "access_token": creds.token,
        "refresh_token": creds.refresh_token,
        "client_id": token_dict["client_id"],
        "client_secret": token_dict["client_secret"],
        "token_uri": creds.token_uri,
        "expires_at": creds.expiry.isoformat() if creds.expiry else None,
    }


def run_browser_consent_flow(client_id: str, client_secret: str) -> dict:
    """One-time browser flow. Returns the initial token dict."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        },
        scopes=GMAIL_SCOPES,
    )
    creds = flow.run_local_server(port=0, prompt="consent", open_browser=True)
    return {
        "access_token": creds.token,
        "refresh_token": creds.refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
        "token_uri": creds.token_uri,
        "expires_at": creds.expiry.isoformat() if creds.expiry else None,
    }
