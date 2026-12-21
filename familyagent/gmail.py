"""Gmail reading helpers (read-only scope)."""
from __future__ import annotations

import base64
import logging
from datetime import datetime, timedelta, timezone

from google.auth.exceptions import GoogleAuthError
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error

from .emailparse import EmailDoc, parse_message

log = logging.getLogger(__name__)


def retryable_fetch_error(error: Exception) -> bool:
    """A failed download is not evidence that a message has no dates."""
    if isinstance(error, HttpError):
        return error.status_code in (401, 403, 408, 429) or error.status_code >= 500
    return isinstance(error, (GoogleAuthError, HttpLib2Error, OSError))


def build_query(user_query: str, since: datetime) -> str:
    # Gmail's after: accepts epoch seconds, which avoids timezone ambiguity.
    return f"{user_query.strip()} after:{int(since.timestamp())}".strip()


def scan_window_start(last_scan_at: str | None, lookback_days: int, now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    floor = now - timedelta(days=lookback_days)
    if not last_scan_at:
        return floor
    last = datetime.fromisoformat(last_scan_at)
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    # Overlap by a day: mail can arrive with an older Date, and processed ids dedupe.
    return max(floor, last - timedelta(days=1))


def list_message_ids(service, query: str, limit: int) -> list[str]:
    ids: list[str] = []
    page_token = None
    while len(ids) < limit:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=min(100, limit - len(ids)), pageToken=page_token)
            .execute()
        )
        ids.extend(m["id"] for m in resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return ids[:limit]


def fetch_message(service, message_id: str) -> EmailDoc:
    msg = service.users().messages().get(userId="me", id=message_id, format="full").execute()

    def fetch_attachment(att_id: str) -> bytes:
        att = (
            service.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=att_id)
            .execute()
        )
        data = att["data"]
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

    return parse_message(msg, fetch_attachment)
