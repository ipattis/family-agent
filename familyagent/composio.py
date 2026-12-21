"""Optional Google connections through Composio.

Connect Links are private, one-use attempts. Only a verified provider identity
is bound to a local account. The model never sees a key, link or proxy tool.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx
from googleapiclient.discovery import build
from httplib2 import Response

from . import google_auth
from .db import Database
from .secrets import get_secret, set_secret

KEY = "composio_api_key"
BASE = "https://backend.composio.dev/api/v3.1"
GMAIL = "gmail"
CALENDAR = "googlecalendar"
SCOPES = {GMAIL: google_auth.SCOPES[:1], CALENDAR: google_auth.SCOPES[1:]}
GMAIL_REDIRECT = "https://backend.composio.dev/api/v1/auth-apps/add"


class ComposioError(RuntimeError):
    """Safe to return locally. Do not include response payloads or URLs."""


SIGN_IN_FAILED = ("Composio sign-in did not finish. Existing connections are unchanged. "
                  "If Google blocked the app, check the permissions with Composio support.")
GMAIL_SETUP = ("Read-only Gmail requires a custom Google web client. "
               "Choose Set Up Gmail in Gmail Accounts. Your current connections are unchanged.")


def gmail_web_client(raw: bytes) -> dict[str, str]:
    """Validate Google's download locally and send only the two required fields."""
    try:
        data = json.loads(raw) if len(raw) <= 65536 else None
    except (ValueError, RecursionError):
        data = None
    web = data.get("web") if isinstance(data, dict) and "installed" not in data else None
    if not isinstance(web, dict):
        raise ComposioError("Choose the Google Web application JSON for Composio Gmail. "
                            "The Desktop client is for direct Google sign-in.")
    cid, secret = web.get("client_id"), web.get("client_secret")
    if (not isinstance(cid, str) or not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", cid, re.ASCII)
            or not isinstance(secret, str) or not re.fullmatch(r"[!-~]{8,512}", secret)):
        raise ComposioError("The Google web client file is missing a valid client ID or secret.")
    redirects = web.get("redirect_uris")
    if not isinstance(redirects, list) or GMAIL_REDIRECT not in redirects:
        raise ComposioError(f"Add {GMAIL_REDIRECT} under Authorized redirect URIs and download the JSON again.")
    return {"client_id": cid, "client_secret": secret}


def _exact_scopes(spec: object, toolkit: str) -> bool:
    if isinstance(spec, str):
        spec = re.split(r"[,\s]+", spec.strip())
    return (isinstance(spec, list) and all(isinstance(scope, str) for scope in spec)
            and set(spec) == set(SCOPES[toolkit]))


def _matches_config(config: dict, toolkit: str) -> bool:
    """The managed Gmail app cannot request the separate gmail.readonly scope."""
    credentials = config.get("credentials") or {}
    return (config.get("is_composio_managed") is (toolkit == CALENDAR)
            and (config.get("toolkit") or {}).get("slug") == toolkit
            and config.get("auth_scheme") == "OAUTH2" and config.get("status") == "ENABLED"
            and not credentials.get("user_scopes") and _exact_scopes(credentials.get("scopes"), toolkit))


def _check_gmail_grant(current: dict) -> None:
    """Check what Google granted as well as the scopes in the auth config."""
    state = current.get("state") or {}
    sources = (state.get("val"), current.get("data"), current.get("params"))
    grants = [s["scope"] for s in sources if isinstance(s, dict) and "scope" in s]
    if (not grants or not all(_exact_scopes(scope, GMAIL) for scope in grants)
            or current.get("requested_user_scopes")
            or not _exact_scopes(current.get("requested_scopes"), GMAIL)):
        raise ComposioError("Could not verify read-only Gmail access. Check the Google permissions "
                            "and reconnect Gmail. No messages were requested.")


def _id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", value):
        raise ComposioError("Composio returned an invalid identifier. Try connecting again.")
    return value


class Client:
    def __init__(self, key: str | None = None, transport: httpx.BaseTransport | None = None):
        self.key = (key if key is not None else get_secret(KEY) or "").strip()
        if not self.key or not self.key.isascii() or not self.key.isprintable() or " " in self.key:
            raise ComposioError("Enter a Composio project API key in Gmail Accounts.")
        self.transport = transport

    def request(self, method: str, path: str, **kwargs) -> dict:
        # No raw exceptions from the proxy. Provider errors can contain mail
        # content, OAuth state, request arguments, and other personal details.
        try:
            with httpx.Client(transport=self.transport, timeout=30, follow_redirects=False) as session:
                result = session.request(method, BASE + path, headers={"x-api-key": self.key}, **kwargs)
        except httpx.HTTPError:
            raise ComposioError("Could not reach Composio. Check your connection and retry.") from None
        if result.status_code == 401:
            raise ComposioError("Composio rejected the project API key. Check it in Gmail Accounts.")
        if result.status_code == 403:
            raise ComposioError("Composio denied access. Check the project key permissions and account access.")
        if result.status_code == 429:
            raise ComposioError("Composio rate limit reached. Retry later.")
        if not result.is_success:
            raise ComposioError(f"Composio request failed (HTTP {result.status_code}). Check the project settings.")
        try:
            data = result.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ComposioError("Unexpected reply from Composio.")
        return data

    def check_config(self, config_id: str, toolkit: str) -> None:
        config = self.request("GET", "/auth_configs/" + _id(config_id))
        if config.get("id") != config_id or not _matches_config(config, toolkit):
            raise ComposioError("Could not confirm limited Google permissions in Composio. No account was switched.")

    def find_config(self, toolkit: str) -> str | None:
        params = {"toolkit_slug": toolkit}
        seen = set()
        matches = set()
        while True:
            result = self.request("GET", "/auth_configs", params=params)
            matches.update(_id(r.get("id")) for r in result.get("items", []) if _matches_config(r, toolkit))
            if toolkit == GMAIL and len(matches) > 1:
                raise ComposioError("Use one enabled custom read-only Gmail configuration in this family project.")
            cursor = result.get("next_cursor")
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in seen:
                raise ComposioError("Could not list the Composio auth configurations.")
            seen.add(cursor)
            params["cursor"] = cursor
        if not matches:
            return None
        config_id = sorted(matches)[0]
        self.check_config(config_id, toolkit)
        return config_id

    def configure_gmail(self, raw: bytes) -> str:
        """Set up a custom web client once without replacing existing accounts."""
        credentials = gmail_web_client(raw)
        if self.find_config(GMAIL):
            raise ComposioError("A custom read-only Gmail configuration already exists. "
                                "Use Connect Gmail or Use Composio for Gmail to sign in.")
        result = self.request("POST", "/auth_configs", json={
            "toolkit": {"slug": GMAIL},
            "auth_config": {
                "type": "use_custom_auth",
                # The v3.1 REST request requires authScheme, although its
                # response and the Python SDK both use auth_scheme.
                "authScheme": "OAUTH2",
                "name": "Family Agent Gmail",
                "credentials": {**credentials, "oauth_redirect_uri": GMAIL_REDIRECT,
                                "scopes": ",".join(SCOPES[GMAIL])},
            },
        })
        config_id = _id((result.get("auth_config") or {}).get("id"))
        self.check_config(config_id, GMAIL)
        return config_id

    def auth_config(self, toolkit: str) -> str:
        """Reuse a custom read-only Gmail config or a managed Calendar config."""
        existing = self.find_config(toolkit)
        if existing:
            return existing
        if toolkit == GMAIL:
            raise ComposioError(GMAIL_SETUP)
        result = self.request("POST", "/auth_configs", json={
            "toolkit": {"slug": toolkit},
            "auth_config": {
                "type": "use_composio_managed_auth",
                "credentials": {"scopes": ",".join(SCOPES[toolkit])},
            },
        })
        config_id = _id((result.get("auth_config") or {}).get("id"))
        self.check_config(config_id, toolkit)
        return config_id


@dataclass(frozen=True)
class Connection:
    toolkit: str
    owner: str
    config_id: str
    connection_id: str

    def active(self, client: Client) -> bool:
        current = client.request("GET", "/connected_accounts/" + _id(self.connection_id))
        config = current.get("auth_config") or {}
        if (current.get("id") != self.connection_id or current.get("user_id") != self.owner
                or config.get("id") != self.config_id
                or config.get("is_composio_managed") is not (self.toolkit == CALENDAR)
                or (current.get("toolkit") or {}).get("slug") != self.toolkit
                or (current.get("experimental") or {}).get("account_type", "PRIVATE") != "PRIVATE"):
            raise ComposioError("Composio connection did not match the requested account and permissions.")
        if current.get("status") in ("INITIALIZING", "INITIATED", "INACTIVE", "PENDING"):
            return False
        if current.get("status") != "ACTIVE" or config.get("is_disabled"):
            raise google_auth.NotConfigured(google_auth.RECONNECT_MESSAGE)
        if self.toolkit == GMAIL:
            client.check_config(self.config_id, self.toolkit)
            _check_gmail_grant(current)
        return True

    def service(self, client: Client):
        # Reuse the same bundled Google discovery documents, message parser,
        # pagination and calendar patch/delete semantics as a direct connection.
        name, version = ("gmail", "v1") if self.toolkit == GMAIL else ("calendar", "v3")
        return build(name, version, http=GoogleTransport(client, self), cache_discovery=False, static_discovery=True)


class GoogleTransport:
    """Small httplib2-compatible transport for only the operations Family Agent uses."""

    def __init__(self, client: Client, connection: Connection):
        self.client = client
        self.connection = connection

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        url = urlsplit(uri)
        path = unquote(url.path)
        if self.connection.toolkit == GMAIL:
            allowed = (method == "GET" and url.netloc == "gmail.googleapis.com" and
                       re.fullmatch(r"/gmail/v1/users/me/(?:profile|messages(?:/[^/]+(?:/attachments/[^/]+)?)?)", path))
        else:
            events = r"/calendar/v3/calendars/[^/]+/events"
            allowed = url.netloc == "www.googleapis.com" and (
                (method == "GET" and path == "/calendar/v3/users/me/calendarList")
                or (method == "POST" and re.fullmatch(events, path))
                or (method in ("PATCH", "DELETE") and re.fullmatch(events + "/[^/]+", path))
            )
        if not allowed or url.scheme != "https" or url.fragment or set(path.split("/")) & {".", ".."}:
            raise ComposioError("Unsupported Google request.")
        payload = {
            "connected_account_id": self.connection.connection_id, "user_id": self.connection.owner,
            "endpoint": f"https://{url.netloc}{url.path}", "method": method,
            # Direct v3.1 REST uses "type" here. The session SDK uses "in".
            "parameters": [{"type": "query", "name": k, "value": v} for k, v in parse_qsl(url.query)],
        }
        if body:
            payload["body"] = json.loads(body)
        reply = self.client.request("POST", "/tools/execute/proxy", json=payload)
        status, data = reply.get("status"), reply.get("data")
        if not isinstance(status, int) or status < 200 or status >= 600:
            raise ComposioError("Invalid provider response from Composio.")
        if status == 401:
            raise google_auth.NotConfigured(google_auth.RECONNECT_MESSAGE)
        if self.connection.toolkit == CALENDAR and method in ("POST", "PATCH") and status == 400:
            error = data.get("error") if isinstance(data, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            if message in ("Invalid start time.", "Invalid end time.", "The specified time range is empty."):
                raise ComposioError("Google Calendar rejected the event time. Check its dates and start and end times.")
            raise ComposioError("Google Calendar rejected the requested change (HTTP 400). Check the event details.")
        if not 200 <= status < 300:
            # Preserve Google's 404/410 so calendar sync can respect deletions.
            if self.connection.toolkit == GMAIL or status not in (404, 410):
                raise ComposioError(f"Google request through Composio failed (HTTP {status}). Check the connection.")
            data = {"error": {"code": status, "message": "Calendar event unavailable"}}
        if status != 204 and not isinstance(data, dict):
            raise ComposioError("Incomplete Google response from Composio.")
        return Response({"status": str(status), "content-type": "application/json"}), (
            b"" if status == 204 else json.dumps(data).encode()
        )


@dataclass(frozen=True)
class Attempt:
    connection: Connection
    email: str
    expires: float


class Connections:
    """Account routing and short-lived, server-side Connect Link state."""

    def __init__(self, db: Database, client_factory=Client):
        self.db = db
        self.client_factory = client_factory
        self.pending: dict[str, Attempt] = {}
        self._lock = threading.Lock()

    def lookup(self, email: str, toolkit: str) -> Connection | None:
        row = self.db.one(
            "SELECT toolkit, owner, config_id, connection_id FROM composio_connections c "
            "JOIN accounts a ON c.account_id=a.id WHERE a.email=? AND c.toolkit=?", (email, toolkit)
        )
        return Connection(**dict(row)) if row else None

    def save_key(self, key: str) -> None:
        with self._lock:
            client = self.client_factory(key.strip())
            # Verify the key works and belongs to the same project before replacing it.
            result = client.request("GET", "/auth_configs", params={"limit": 1})
            if not isinstance(result.get("items"), list):
                raise ComposioError("Could not verify the Composio project key.")
            for row in self.db.query("SELECT DISTINCT config_id FROM composio_connections"):
                config_id = _id(row["config_id"])
                if client.request("GET", f"/auth_configs/{config_id}").get("id") != config_id:
                    raise ComposioError("Use a key for the existing Composio project.")
            set_secret(KEY, client.key)
            self.pending.clear()

    def configure_gmail(self, raw: bytes) -> None:
        with self._lock:
            self.client_factory().configure_gmail(raw)

    def start(self, toolkit: str, email: str) -> dict:
        email = email.strip().lower()
        if toolkit not in SCOPES or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
            raise ComposioError("Enter the Google email address you will sign in with.")
        if toolkit == CALENDAR and not self.db.one("SELECT 1 FROM accounts WHERE email=? COLLATE NOCASE", (email,)):
            raise ComposioError("Connect this Gmail address first, then connect its calendar.")
        with self._lock:
            client = self.client_factory()
            config_id = client.auth_config(toolkit)
            # Random, private IDs keep family members separate, including when
            # two people authorize the same toolkit in this project.
            owner = "family_" + secrets.token_hex(16)
            result = client.request("POST", "/connected_accounts/link", json={
                "auth_config_id": config_id, "user_id": owner,
            })
            url = result.get("redirect_url") or ""
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc != "connect.composio.dev"
                    or not parsed.path.startswith("/link/")):
                raise ComposioError("Composio did not return a valid hosted sign-in link.")
            connection = Connection(toolkit, owner, config_id, _id(result.get("connected_account_id")))
            ticket = secrets.token_urlsafe(24)
            now = time.monotonic()
            self.pending = {k: v for k, v in self.pending.items() if v.expires > now
                            and (v.email, v.connection.toolkit) != (email, toolkit)}
            self.pending[ticket] = Attempt(connection, email, now + 600)
            return {"ticket": ticket, "url": url}

    @staticmethod
    def _check_identity(service, toolkit: str, email: str) -> None:
        if toolkit == GMAIL:
            profile = service.users().getProfile(userId="me", fields="emailAddress").execute()
            address = profile.get("emailAddress")
        else:
            # A writable shared calendar is not proof of account ownership.
            page, address = None, None
            while True:
                result = service.calendarList().list(
                    fields="nextPageToken,items(id,primary)", pageToken=page,
                ).execute()
                address = next((row.get("id") for row in result.get("items", []) if row.get("primary")), None)
                page = result.get("nextPageToken")
                if address or not page:
                    break
        if not address or address.casefold() != email.casefold():
            raise ComposioError("Google account mismatch. The existing connection was kept. "
                                "Check the sign-in address and remove the unused connection in Composio.")

    def finish(self, ticket: str) -> dict:
        with self._lock:
            attempt = self.pending.get(ticket)
            if not attempt or attempt.expires <= time.monotonic():
                self.pending.pop(ticket, None)
                raise ComposioError(SIGN_IN_FAILED)
            connection, email = attempt.connection, attempt.email
            client = self.client_factory()
            try:
                if not connection.active(client):
                    return {"connected": False}
                service = connection.service(client)
                self._check_identity(service, connection.toolkit, email)
                if connection.toolkit == GMAIL:
                    # Profile access alone does not confirm that message reads
                    # work. Ask for IDs only before replacing a working inbox.
                    service.users().messages().list(
                        userId="me", maxResults=1, fields="messages(id),resultSizeEstimate"
                    ).execute()
            except google_auth.NotConfigured:
                # The attempted link failed. The existing sign-in may still
                # work, so don't tell the user to reconnect that account.
                self.pending.pop(ticket)
                raise ComposioError(SIGN_IN_FAILED) from None
            # Reuse account_id so the query, scan cursor, history and event
            # links survive a switch. Never replace a route on a failed check.
            with self.db.tx() as tx:
                account = self.db.one("SELECT * FROM accounts WHERE email=? COLLATE NOCASE", (email,))
                if account is None and connection.toolkit == CALENDAR:
                    raise ComposioError("This account was disconnected during sign-in.")
                account_id = account["id"] if account else self.db.add_account(email)
                if account and connection.toolkit == GMAIL and google_auth.needs_reconnect(account["last_error"]):
                    tx.execute("UPDATE accounts SET last_error=NULL WHERE id=?", (account_id,))
                tx.execute(
                    "INSERT INTO composio_connections (account_id, toolkit, owner, config_id, connection_id) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(account_id, toolkit) DO UPDATE SET "
                    "owner=excluded.owner, config_id=excluded.config_id, connection_id=excluded.connection_id",
                    (account_id, connection.toolkit, connection.owner, connection.config_id, connection.connection_id),
                )
            self.pending.pop(ticket)
            return {"connected": True, "email": email}

    def service(self, email: str, toolkit: str):
        link = self.lookup(email, toolkit)
        if link is None:
            factory = google_auth.gmail_service if toolkit == GMAIL else google_auth.calendar_service
            return factory(email)
        # A failure must never redirect requests to another account or provider.
        client = self.client_factory()
        if not link.active(client):
            raise google_auth.NotConfigured(google_auth.RECONNECT_MESSAGE)
        service = link.service(client)
        self._check_identity(service, toolkit, email)
        return service
