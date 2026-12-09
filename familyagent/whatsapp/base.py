from __future__ import annotations

from abc import ABC, abstractmethod


class WhatsAppError(RuntimeError):
    pass


class WhatsAppSender(ABC):
    name = "base"

    @abstractmethod
    def send(self, target: str, text: str) -> None: ...

    def status(self) -> dict:
        return {"ok": True}

    def list_chats(self) -> list[dict]:
        """[{id, name, group}] - only providers that can see chats implement this."""
        return []


def chunk_text(text: str, limit: int = 3500) -> list[str]:
    """Split on paragraph boundaries so long digests stay readable."""
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for para in text.split("\n\n"):
        candidate = f"{cur}\n\n{para}" if cur else para
        if len(candidate) <= limit:
            cur = candidate
            continue
        if cur:
            chunks.append(cur)
        while len(para) > limit:
            chunks.append(para[:limit])
            para = para[limit:]
        cur = para
    if cur:
        chunks.append(cur)
    return chunks
