"""Meta WhatsApp Business Cloud API sender (official; 1:1 messages to a phone number).

Limits: cannot post into group chats, and free-form text is only delivered inside the
24h customer-service window (the recipient must have messaged your business number
recently). Outside that window Meta requires an approved template.
Token is stored in the Keychain as `whatsapp_cloud_token`.
"""
from __future__ import annotations

import re

import httpx

from ..config import WhatsAppSettings
from ..secrets import get_secret
from .base import WhatsAppError, WhatsAppSender, chunk_text


class CloudAPISender(WhatsAppSender):
    name = "cloud_api"

    def __init__(self, s: WhatsAppSettings, transport=None):
        self.s = s
        self._http = httpx.Client(
            base_url=f"https://graph.facebook.com/{s.cloud_api_version}",
            timeout=30,
            headers={"Authorization": f"Bearer {get_secret('whatsapp_cloud_token') or ''}"},
            transport=transport,
        )

    def status(self) -> dict:
        ok = bool(self.s.cloud_phone_number_id and get_secret("whatsapp_cloud_token"))
        return {"ok": ok, "connected": ok}

    def send(self, target: str, text: str) -> None:
        to = re.sub(r"[^\d]", "", target)
        if not to:
            raise WhatsAppError("Cloud API target must be a phone number in international format.")
        if not self.s.cloud_phone_number_id:
            raise WhatsAppError("Set the Cloud API phone number ID.")
        for part in chunk_text(text):
            r = self._http.post(
                f"/{self.s.cloud_phone_number_id}/messages",
                json={
                    "messaging_product": "whatsapp",
                    "to": to,
                    "type": "text",
                    "text": {"body": part, "preview_url": False},
                },
            )
            if r.status_code >= 400:
                raise WhatsAppError(f"Cloud API error {r.status_code}: {r.text[:300]}")
