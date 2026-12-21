"""Phone alerts deliberately have no access to the digest or WhatsApp chat."""
from __future__ import annotations

TITLE = "Family Agent"


def message(test: bool) -> str:
    if test:
        return "This is a test notification from Family Agent."
    return "Your family digest is ready in WhatsApp."


class PushError(RuntimeError):
    """Safe to display in the app and Activity. Never include a provider response."""
