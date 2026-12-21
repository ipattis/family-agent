"""Turn a Gmail API message (format=full) into plain text + structured calendar data."""
from __future__ import annotations

import base64
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_PDF_CHARS = 8000


@dataclass
class IcsEvent:
    uid: str
    summary: str
    start: str  # ISO date or datetime (local, tz-aware string when known)
    end: str | None
    all_day: bool
    location: str | None
    description: str | None
    cancelled: bool = False


@dataclass
class EmailDoc:
    message_id: str
    thread_id: str
    subject: str
    sender: str
    to: str
    date: str
    body: str
    ics_events: list[IcsEvent] = field(default_factory=list)
    attachment_texts: list[tuple[str, str]] = field(default_factory=list)  # (filename, text)

    def as_prompt_text(self, max_chars: int) -> str:
        parts = [
            f"From: {self.sender}",
            f"To: {self.to}",
            f"Date: {self.date}",
            f"Subject: {self.subject}",
            "",
            self.body.strip(),
        ]
        for name, text in self.attachment_texts:
            parts += ["", f"--- Attachment: {name} ---", text.strip()]
        out = "\n".join(parts)
        if len(out) > max_chars:
            out = out[:max_chars] + "\n[...truncated...]"
        return out


def _b64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text("\n")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def strip_quoted_replies(text: str) -> str:
    """Drop the quoted history under 'On <date>, X wrote:' to save tokens."""
    m = re.search(r"\n(On .{5,200}wrote:|-----Original Message-----|From: .+\nSent: )", text)
    if m and m.start() > 200:
        return text[: m.start()]
    return text


def parse_ics(raw: bytes) -> list[IcsEvent]:
    from icalendar import Calendar

    events: list[IcsEvent] = []
    try:
        cal = Calendar.from_ical(raw)
    except Exception as e:  # malformed invites are common
        log.warning("could not parse ics: %s", e)
        return events
    method = str(cal.get("METHOD", "")).upper()
    for comp in cal.walk("VEVENT"):
        dtstart = comp.get("DTSTART")
        if dtstart is None:
            continue
        start = dtstart.dt
        end_prop = comp.get("DTEND")
        end = end_prop.dt if end_prop is not None else None
        all_day = isinstance(start, date) and not isinstance(start, datetime)
        status = str(comp.get("STATUS", "")).upper()
        events.append(
            IcsEvent(
                uid=str(comp.get("UID", "")),
                summary=str(comp.get("SUMMARY", "")).strip() or "(untitled event)",
                start=start.isoformat(),
                end=end.isoformat() if end is not None else None,
                all_day=all_day,
                location=str(comp.get("LOCATION")) if comp.get("LOCATION") else None,
                description=str(comp.get("DESCRIPTION")) if comp.get("DESCRIPTION") else None,
                cancelled=method == "CANCEL" or status == "CANCELLED",
            )
        )
    return events


def pdf_to_text(raw: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(raw))
        chunks = []
        total = 0
        for page in reader.pages:
            t = page.extract_text() or ""
            chunks.append(t)
            total += len(t)
            if total > MAX_PDF_CHARS:
                break
        return "\n".join(chunks)[:MAX_PDF_CHARS]
    except Exception as e:
        log.warning("could not read pdf: %s", e)
        return ""


def parse_message(
    msg: dict, fetch_attachment: Callable[[str], bytes] | None = None
) -> EmailDoc:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    plain: list[str] = []
    html: list[str] = []
    doc = EmailDoc(
        message_id=msg["id"],
        thread_id=msg.get("threadId", msg["id"]),
        subject=headers.get("subject", "(no subject)"),
        sender=headers.get("from", ""),
        to=headers.get("to", ""),
        date=headers.get("date", ""),
        body="",
    )

    def data_of(part: dict) -> bytes | None:
        body = part.get("body", {})
        if body.get("data"):
            return _b64(body["data"])
        if body.get("attachmentId") and fetch_attachment and body.get("size", 0) <= MAX_ATTACHMENT_BYTES:
            # Let the scanner retry a failed provider request. A message
            # with its only dates in an attachment is otherwise lost.
            return fetch_attachment(body["attachmentId"])
        return None

    def walk(part: dict) -> None:
        mime = (part.get("mimeType") or "").lower()
        filename = part.get("filename") or ""
        if part.get("parts"):
            for p in part["parts"]:
                walk(p)
            return
        if mime == "text/calendar" or filename.lower().endswith(".ics"):
            raw = data_of(part)
            if raw:
                doc.ics_events.extend(parse_ics(raw))
            return
        if mime == "application/pdf" or filename.lower().endswith(".pdf"):
            raw = data_of(part)
            if raw:
                text = pdf_to_text(raw)
                if text.strip():
                    doc.attachment_texts.append((filename or "attachment.pdf", text))
            return
        if filename:  # other attachments (images, docs) are ignored
            return
        if mime == "text/plain":
            raw = data_of(part)
            if raw:
                plain.append(raw.decode("utf-8", errors="replace"))
        elif mime == "text/html":
            raw = data_of(part)
            if raw:
                html.append(raw.decode("utf-8", errors="replace"))

    walk(payload)
    if plain and sum(len(p.strip()) for p in plain) > 40:
        body = "\n\n".join(plain)
    elif html:
        body = "\n\n".join(html_to_text(h) for h in html)
    else:
        body = "\n\n".join(plain) or msg.get("snippet", "")
    doc.body = strip_quoted_replies(body.replace("\r\n", "\n"))
    return doc
