"""Ask the local model which family obligations an email contains."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from dateutil import parser as dtparser
from pydantic import BaseModel, ValidationError, field_validator

from .config import Settings
from .emailparse import EmailDoc, IcsEvent
from .event_text import schedule_summary
from .llm import LLMClient
from .participants import aliases, booked_sessions, child_label, named_in_notes, split_names
from .school import FAMILY_RULES, check_item, pupils

log = logging.getLogger(__name__)

_nullable_str = {"type": ["string", "null"]}

OBLIGATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["relevant", "summary", "obligations"],
    "properties": {
        "relevant": {"type": "boolean"},
        "summary": {"type": "string"},
        "obligations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "action", "existing_id", "title", "kind", "start", "end", "all_day",
                    "location", "children", "organization", "notes", "action_required", "confidence",
                ],
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update", "cancel"]},
                    "existing_id": {"type": ["integer", "null"]},
                    "title": {"type": "string"},
                    "kind": {"type": "string", "enum": ["event", "deadline", "task"]},
                    "start": {"type": "string"},
                    "end": _nullable_str,
                    "all_day": {"type": "boolean"},
                    "location": _nullable_str,
                    "children": {"type": "array", "items": {"type": "string"}},
                    "organization": _nullable_str,
                    "notes": {"type": "string"},
                    "action_required": _nullable_str,
                    "confidence": {"type": "number"},
                },
            },
        },
    },
}

SYSTEM_PROMPT = FAMILY_RULES + "\n\n" + """You are the scheduling assistant for a busy family. You read one email at a time \
and extract every concrete, dated obligation the family must act on or attend: school events, \
early dismissals and closures, practices, games, rehearsals, recitals, lessons, appointments, \
field trips, picture days, permission-slip / form / payment deadlines, sign-up deadlines, \
volunteer shifts, things to bring on a specific day.

Rules:
- Only extract items with a specific date (and time if given). Ignore vague "coming soon" items, \
marketing, receipts, generic newsletters without dated items, and events clearly not for this family.
- Resolve relative dates ("next Friday", "tomorrow") against the email's sent date. Use the \
family's timezone. Format start/end as "YYYY-MM-DD" for all-day items or "YYYY-MM-DDTHH:MM" \
(24h, local time) for timed items. Keep both start and end for every supplied time range.
If an end time is not given for a timed event, use null.
- kind: "event" = something to attend; "deadline" = something due by a date (forms, payments, \
RSVPs); "task" = something to do or bring on a date.
- For school events, preserve any explicit audience at the start of notes (e.g. "Years 3 and 4 only").
Use the matching child's name only for a unique match. Skip excluded groups. For a whole-school
notice or an unspecified group use children [] and say who is eligible in notes. Do not
pick the first child or assume the same child for every event in a newsletter.
- For a booking, read all participant lines. Put every registered sibling in the children array
on the same event, one event per session. Use the preferred names before parentheses in FAMILY
CONTEXT, in booking order. Keep separate registrations separate. Use [] when unknown.
- action_required: a short imperative if the family must do something ("Return signed slip", \
"Pay $15 online", "Bring water bottle"), else null.
- If the email changes or cancels an obligation listed under KNOWN OBLIGATIONS, use action \
"update" or "cancel" with its existing_id and give the full corrected details. Otherwise use \
"create" with existing_id null. Never create a duplicate of a known obligation.
- title: short and specific, e.g. "Soccer practice", "Picture day", "Field trip permission slip due". \
Do not include the child's name in the title.
- confidence: 0.0-1.0, how sure you are that this is a real obligation for this family with the \
right date/time.
- relevant: false and obligations [] if nothing qualifies. In the short email summary, include
the children's names, dates and both start and end times when supplied.
Respond with JSON only."""


class Extracted(BaseModel):
    action: Literal["create", "update", "cancel"] = "create"
    existing_id: int | None = None
    title: str
    kind: Literal["event", "deadline", "task"] = "event"
    start: str
    end: str | None = None
    all_day: bool = False
    location: str | None = None
    child: str | None = None
    organization: str | None = None
    notes: str = ""
    action_required: str | None = None
    confidence: float = 0.5

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))


@dataclass
class ExtractionResult:
    relevant: bool
    summary: str
    obligations: list[Extracted]


def normalize_when(value: str | None, all_day: bool, tz: ZoneInfo) -> tuple[str | None, bool]:
    """Return (local ISO string, all_day) or (None, all_day) if unparseable."""
    if not value:
        return None, all_day
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value).isoformat(), True
        dt = dtparser.isoparse(value) if re.match(r"\d{4}-\d{2}-\d{2}", value) else dtparser.parse(value)
    except (ValueError, OverflowError):
        return None, all_day
    if dt.tzinfo is not None:
        dt = dt.astimezone(tz).replace(tzinfo=None)
    if all_day:
        return dt.date().isoformat(), True
    return dt.replace(second=0, microsecond=0).isoformat(timespec="minutes"), False


def fingerprint(title: str, start: str, child: str | None) -> str:
    t = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    t = " ".join(w for w in t.split() if w not in {"the", "a", "an", "for", "and", "of"})[:40]
    participants = " & ".join(sorted(set(split_names((child or "").casefold()))))
    return f"{start[:10]}|{participants}|{t}"


def ics_to_extracted(ev: IcsEvent) -> Extracted:
    return Extracted(
        action="cancel" if ev.cancelled else "create",
        title=ev.summary,
        kind="event",
        start=ev.start,
        end=ev.end,
        all_day=ev.all_day,
        location=ev.location,
        notes=(ev.description or "")[:1000],
        confidence=0.95,
    )


def build_messages(
    doc: EmailDoc, settings: Settings, known: list[dict], today: date
) -> list[dict[str, str]]:
    known_txt = "\n".join(
        f"- id={k['id']}: {k['title']} | {k['start']} to {k.get('end') or '-'} | children={k.get('child') or '-'} | "
        f"org={k.get('organization') or '-'}"
        for k in known
    ) or "(none)"
    ics_txt = ""
    if doc.ics_events:
        ics_txt = "\n\nCALENDAR INVITES ATTACHED (already parsed, authoritative times):\n" + "\n".join(
            f"- {e.summary} | {e.start} -> {e.end} | {'CANCELLED' if e.cancelled else 'active'}"
            for e in doc.ics_events
        )
    user = (
        f"FAMILY CONTEXT:\n{settings.family_context.strip()}\n"
        + (f"Children: {', '.join(settings.children)}\n" if settings.children else "")
        + f"\nTimezone: {settings.timezone}. Today is {today.isoformat()} ({today.strftime('%A')}).\n\n"
        f"KNOWN OBLIGATIONS (upcoming, from earlier emails):\n{known_txt}\n\n"
        f"EMAIL:\n{doc.as_prompt_text(settings.llm.max_email_chars)}{ics_txt}"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def extract(
    llm: LLMClient, doc: EmailDoc, settings: Settings, known: list[dict], today: date | None = None
) -> ExtractionResult:
    tz = ZoneInfo(settings.timezone)
    today = today or datetime.now(tz).date()
    raw = llm.chat_json(build_messages(doc, settings, known, today), OBLIGATION_SCHEMA)
    if not isinstance(raw, dict):
        raw = {}
    lookup = aliases(settings)
    sessions = booked_sessions(doc.body, lookup)
    items: list[Extracted] = []
    for item in raw.get("obligations") or []:
        try:
            extracted = Extracted.model_validate(item)
            names = item.get("children")
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                names = split_names(extracted.child)  # older or unconstrained models
            extracted.child = child_label(names, lookup) or named_in_notes(extracted.notes, lookup)
            items.append(extracted)
        except ValidationError as e:
            log.warning("dropping malformed obligation %s: %s", item, e)
    # Calendar attachments are authoritative: include any the model missed.
    have = {fingerprint(i.title, i.start, None)[:10] + i.title.lower() for i in items}
    for ev in doc.ics_events:
        x = ics_to_extracted(ev)
        if fingerprint(x.title, x.start, None)[:10] + x.title.lower() not in have:
            items.append(x)

    cleaned: list[Extracted] = []
    cutoff = today - timedelta(days=1)
    for it in items:
        start, all_day = normalize_when(it.start, it.all_day, tz)
        if start is None:
            log.info("dropping obligation with unparseable date: %s", it)
            continue
        end, _ = normalize_when(it.end, all_day, tz)
        if end is not None and end < start:
            end = None
        if it.kind == "event" and not all_day and start in sessions:
            booked_end, names = sessions[start]
            if end is None or end == booked_end:
                end, it.child = booked_end, names
        it.start, it.end, it.all_day = start, end, all_day
        if it.action == "create" and date.fromisoformat(start[:10]) < cutoff:
            continue  # already happened
        cleaned.append(it)
    summary = str(raw.get("summary") or "")
    if cleaned and all(i.kind == "event" and i.action == "create" for i in cleaned):
        roster = pupils(settings)
        sessions_for_summary = [i.model_dump() for i in cleaned]
        for session in sessions_for_summary:
            session.update(check_item(session, roster))
        # Include school dates as well as timed bookings. Keep the original
        # context for a general all-day notice with no known participants.
        if any(not s["all_day"] or s["child"] or s.get("status") for s in sessions_for_summary):
            summary = schedule_summary(sessions_for_summary, limit=len(cleaned))
    return ExtractionResult(
        relevant=bool(raw.get("relevant")) or bool(cleaned),
        summary=summary[:300],
        obligations=cleaned,
    )
