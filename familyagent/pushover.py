"""Optional phone alerts. The digest and WhatsApp destination never enter this module."""
from __future__ import annotations

import re

import httpx

from . import push
from .secrets import get_secret

APP_TOKEN = "pushover_app_token"
USER_KEY = "pushover_user_key"
MESSAGES_URL = "https://api.pushover.net/1/messages.json"


class PushoverError(push.PushError):
    """Pushover setup or delivery failed."""


def validate_key(name: str, value: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9]{30}", value):
        label = "app token" if name == APP_TOKEN else "user key"
        raise PushoverError(f"Enter a 30-character Pushover {label} using letters and numbers.")


def credentials(app_token: str = "", user_key: str = "") -> tuple[str, str]:
    """Blank fields reuse saved credentials, including when testing unsaved edits."""
    try:
        token = app_token.strip() or get_secret(APP_TOKEN) or ""
        user = user_key.strip() or get_secret(USER_KEY) or ""
    except Exception:
        raise PushoverError("Couldn’t read the saved Pushover keys. Check Keychain access.") from None
    validate_key(APP_TOKEN, token)
    validate_key(USER_KEY, user)
    return token, user


def send(*, test: bool = False, app_token: str = "", user_key: str = "", transport=None) -> None:
    """Send one normal-priority alert. An accepted request is queued, not proof of delivery."""
    token, user = credentials(app_token, user_key)
    try:
        with httpx.Client(timeout=8, transport=transport) as client:
            response = client.post(MESSAGES_URL, data={
                "token": token, "user": user, "title": push.TITLE, "message": push.message(test),
            })
    except httpx.TimeoutException:
        raise PushoverError("Pushover timed out. Check your phone before trying again.") from None
    except httpx.HTTPError:
        raise PushoverError("Couldn’t reach Pushover. Check your internet connection.") from None

    if response.status_code == 429:
        raise PushoverError("Pushover’s message limit has been reached.")
    if response.status_code >= 500:
        raise PushoverError("Pushover is temporarily unavailable. Try again later.")
    try:
        result = response.json()
    except ValueError:
        raise PushoverError("Pushover returned an unexpected response.") from None
    if not isinstance(result, dict) or "status" not in result:
        raise PushoverError("Pushover returned an unexpected response.")
    if response.status_code != 200 or result["status"] != 1:
        raise PushoverError("Pushover rejected the alert. Check both keys and your registered phone.")
