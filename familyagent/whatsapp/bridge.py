"""Talks to the local WhatsApp bridge (bridge/whatsapp-bridge, a linked-device client).

The bridge links to your own WhatsApp account like WhatsApp Web does, so it can post
into an existing family group chat. It listens on 127.0.0.1 only and requires a
shared token stored in the Keychain as `whatsapp_bridge_token`.
"""
from __future__ import annotations

import httpx

from ..config import WhatsAppSettings
from ..secrets import get_secret
from .base import WhatsAppError, WhatsAppSender, chunk_text


class BridgeSender(WhatsAppSender):
    name = "bridge"

    def __init__(self, s: WhatsAppSettings, transport=None):
        token = get_secret("whatsapp_bridge_token") or ""
        self._http = httpx.Client(
            base_url=s.bridge_url.rstrip("/"),
            timeout=30,
            headers={"Authorization": f"Bearer {token}"},
            transport=transport,
        )

    def _req(self, method: str, path: str, **kw) -> dict:
        try:
            r = self._http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise WhatsAppError(f"WhatsApp bridge not reachable: {e}") from e
        if r.status_code >= 400:
            raise WhatsAppError(f"Bridge error {r.status_code}: {r.text[:300]}")
        return r.json()

    def status(self) -> dict:
        return self._req("GET", "/status")

    def list_chats(self) -> list[dict]:
        return self._req("GET", "/chats").get("chats", [])

    def send(self, target: str, text: str) -> None:
        if not target:
            raise WhatsAppError("No WhatsApp chat selected.")
        for part in chunk_text(text):
            self._req("POST", "/send", json={"jid": target, "text": part})
