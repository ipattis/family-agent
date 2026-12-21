"""Google OAuth for connected accounts (installed-app / loopback redirect flow).

The user creates one "Desktop app" OAuth client in Google Cloud and uploads its
JSON in the app. Each connected Google account then grants read-only Gmail and
Calendar event access; tokens are stored in the Keychain.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .config import oauth_client_path
from .secrets import delete_secret, get_secret, set_secret

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]

# Google allows http on loopback redirect URIs for installed apps.
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
# Google may return scopes in a different order / with extras; don't fail on that.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

_pending: dict[str, Flow] = {}
_pending_lock = threading.Lock()


class NotConfigured(RuntimeError):
    pass


RECONNECT_MESSAGE = "Google sign-in is no longer valid. Choose Reconnect in Gmail Accounts, then Scan Mail."


def needs_reconnect(error: Exception | str | None) -> bool:
    """Recognize rejected credentials, including errors stored by older engines."""
    if isinstance(error, HttpError):
        return error.status_code == 401
    if not isinstance(error, (str, RefreshError, NotConfigured)):
        return False
    text = str(error)
    return (
        text == RECONNECT_MESSAGE
        or "invalid_grant" in text
        or "Token has been expired or revoked" in text
        or text.startswith("No stored Google token")
    )


def client_config() -> dict[str, Any]:
    p = oauth_client_path()
    if not p.exists():
        raise NotConfigured("Add your Google OAuth client JSON under Gmail Accounts first.")
    return json.loads(p.read_text())


def save_client_config(raw: bytes) -> None:
    data = json.loads(raw)
    if "installed" not in data and "web" not in data:
        raise ValueError("Not a Google OAuth client file (expected an 'installed' key).")
    if "web" in data and any(str(uri).startswith("https://backend.composio.dev/")
                             for uri in data["web"].get("redirect_uris", [])):
        raise ValueError("Use Set Up Gmail under Composio for this web client. The direct client is unchanged.")
    p = oauth_client_path()
    p.write_bytes(raw)
    os.chmod(p, 0o600)


def has_client_config() -> bool:
    return oauth_client_path().exists()


def start_flow(redirect_uri: str, login_hint: str | None = None) -> str:
    """Return the Google consent URL; the callback completes it."""
    flow = Flow.from_client_config(client_config(), scopes=SCOPES, redirect_uri=redirect_uri)
    kwargs = {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
    if login_hint:
        kwargs["login_hint"] = login_hint
    url, state = flow.authorization_url(**kwargs)
    with _pending_lock:
        _pending[state] = flow
    return url


def finish_flow(state: str, authorization_response: str) -> str:
    """Exchange the code, store the token, return the account's email address."""
    with _pending_lock:
        flow = _pending.pop(state, None)
    if flow is None:
        raise ValueError("Unknown or expired OAuth state; start again.")
    flow.fetch_token(authorization_response=authorization_response)
    creds = flow.credentials
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    email = gmail.users().getProfile(userId="me").execute()["emailAddress"]
    set_secret(f"google:{email}", creds.to_json())
    return email


def credentials_for(email: str) -> Credentials:
    raw = get_secret(f"google:{email}")
    if not raw:
        raise NotConfigured(f"No stored Google token for {email}; reconnect the account.")
    creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        set_secret(f"google:{email}", creds.to_json())
    return creds


def forget(email: str) -> None:
    delete_secret(f"google:{email}")


def gmail_service(email: str):
    return build("gmail", "v1", credentials=credentials_for(email), cache_discovery=False)


def calendar_service(email: str):
    return build("calendar", "v3", credentials=credentials_for(email), cache_discovery=False)
