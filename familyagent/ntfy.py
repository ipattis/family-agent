"""Phone alerts over ntfy.sh. The unreserved topic is a shared secret."""
from __future__ import annotations

import re
import secrets
import threading

import httpx

from . import push
from .secrets import get_secret, set_secret

TOPIC = "ntfy_topic"
PUBLISH_URL = "https://ntfy.sh/"
_topic_lock = threading.Lock()


class NtfyError(push.PushError):
    """ntfy setup or delivery failed."""


def topic(*, create: bool = False) -> str:
    """Only setup can create a topic. A background send must never silently change it."""
    with _topic_lock:
        try:
            name = get_secret(TOPIC, allow_fallback=False)
            if name is None and create:
                name = secrets.token_hex(16)
                set_secret(TOPIC, name, allow_fallback=False)
                if get_secret(TOPIC, allow_fallback=False) != name:
                    raise RuntimeError("Keychain did not retain the topic")
        except Exception:
            raise NtfyError("Couldn’t access the ntfy topic. Check Keychain access and try again.") from None
    if not name:
        raise NtfyError("Choose Show Topic in WhatsApp → Phone alerts, then subscribe to that ntfy topic.")
    if not re.fullmatch(r"[0-9a-f]{32}", name):
        raise NtfyError("The saved ntfy topic is invalid. Check its Keychain entry.")
    return name


def send(*, test: bool = False, transport=None) -> None:
    """Publish JSON to the root so the topic never appears in HTTP request logs."""
    name = topic()
    try:
        with httpx.Client(timeout=8, transport=transport) as client:
            response = client.post(PUBLISH_URL, json={
                "topic": name, "title": push.TITLE, "message": push.message(test),
            })
    except httpx.TimeoutException:
        raise NtfyError("ntfy timed out. Check your phone before trying again.") from None
    except httpx.HTTPError:
        raise NtfyError("Couldn’t reach ntfy. Check your internet connection.") from None

    if response.status_code == 429:
        raise NtfyError("The ntfy message limit has been reached.")
    if response.status_code >= 500:
        raise NtfyError("ntfy is temporarily unavailable. Try again later.")
    if response.status_code != 200:
        raise NtfyError("ntfy rejected the alert. Check your topic in Phone alerts.")
    try:
        result = response.json()
    except ValueError:
        raise NtfyError("ntfy returned an unexpected response.") from None
    if not isinstance(result, dict) or result.get("event") != "message" or result.get("topic") != name:
        raise NtfyError("ntfy returned an unexpected response.")
