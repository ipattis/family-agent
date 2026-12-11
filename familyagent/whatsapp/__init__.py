"""WhatsApp senders. `bridge` posts into any chat incl. groups; `cloud_api` is Meta's official 1:1 API."""
from __future__ import annotations

from ..config import WhatsAppSettings
from .base import WhatsAppError, WhatsAppSender
from .bridge import BridgeSender
from .cloud_api import CloudAPISender


def make_sender(s: WhatsAppSettings, transport=None) -> WhatsAppSender:
    if s.provider == "cloud_api":
        return CloudAPISender(s, transport=transport)
    return BridgeSender(s, transport=transport)


__all__ = ["WhatsAppError", "WhatsAppSender", "make_sender", "BridgeSender", "CloudAPISender"]
