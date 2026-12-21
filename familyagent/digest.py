"""Build and send the periodic WhatsApp digest."""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Settings
from .db import Database, utcnow
from .event_text import schedule_summary, time_span
from .llm import LLMClient
from .participants import aliases, named_in_notes, split_names
from .school import FAMILY_RULES, check_item, pupils, valid_intro

log = logging.getLogger(__name__)


def _day_label(d: date, today: date) -> str:
    if d == today:
        return f"Today · {d.strftime('%a %b %-d')}"
    if d == today + timedelta(days=1):
        return f"Tomorrow · {d.strftime('%a %b %-d')}"
    return d.strftime("%A %b %-d")


def _line(ob) -> str:
    who = f"{ob['child']}: " if ob["child"] else ""
    span = time_span(ob)
    when = f"{span} " if span else ""
    title = ob["title"]
    if ob["kind"] == "deadline" and not title.lower().startswith("due"):
        title = f"Due: {title}"
    loc = f" ({ob['location']})" if ob["location"] else ""
    flag = " _(needs review)_" if ob["status"] == "proposed" else ""
    return f"• {when}{who}{title}{loc}{flag}"


def collect(db: Database, settings: Settings, today: date) -> dict:
    horizon = today + timedelta(days=settings.whatsapp.horizon_days)
    rows = db.query(
        "SELECT * FROM obligations WHERE status IN ('approved', 'proposed') "
        "AND substr(start, 1, 10) >= ? AND substr(start, 1, 10) <= ? ORDER BY start",
        (today.isoformat(), horizon.isoformat()),
    )
    last = db.one("SELECT sent_at FROM digests WHERE status = 'sent' ORDER BY id DESC LIMIT 1")
    since = last["sent_at"] if last else "1970-01-01"
    cancelled = db.query(
        "SELECT * FROM obligations WHERE status = 'cancelled' AND updated_at > ? "
        "AND substr(start, 1, 10) >= ? ORDER BY start",
        (since, today.isoformat()),
    )
    pending_review = db.one("SELECT COUNT(*) AS n FROM obligations WHERE status = 'proposed'")["n"]
    roster = pupils(settings)
    lookup = aliases(settings)

    def checked(row):
        item = dict(row)
        if not item["child"]:
            item["child"] = named_in_notes(item["notes"] or "", lookup)
        return {**item, **check_item(item, roster)}

    return {
        "items": [checked(r) for r in rows],
        "cancelled": [checked(r) for r in cancelled],
        "pending_review": pending_review,
        "horizon": horizon,
    }


def render(data: dict, settings: Settings, today: date, intro: str | None = None) -> str:
    out = [f"*Family agenda – {today.strftime('%a %b %-d')}*"]
    if intro:
        out.append(intro.strip())
    items = data["items"]
    if not items:
        out.append(f"Nothing scheduled in the next {settings.whatsapp.horizon_days} days. 🎉")
    by_day: dict[date, list] = defaultdict(list)
    for ob in items:
        by_day[date.fromisoformat(ob["start"][:10])].append(ob)
    for d in sorted(by_day):
        day_items = sorted(by_day[d], key=lambda o: (not o["all_day"], o["start"]))
        out.append("")
        out.append(f"*{_day_label(d, today)}*")
        out.extend(_line(o) for o in day_items)

    actions = [o for o in items if o["action_required"]]
    if actions:
        out += ["", "*To do*"]
        for o in actions:
            d = date.fromisoformat(o["start"][:10])
            who = f"{o['child']} – " if o["child"] else ""
            out.append(f"• {who}{o['action_required']} (by {d.strftime('%a %-d')})")
    if data["cancelled"]:
        out += ["", "*Cancelled*"]
        for o in data["cancelled"]:
            d = date.fromisoformat(o["start"][:10])
            who = f"{o['child']}: " if o["child"] else ""
            span = time_span(o)
            when = f", {span}" if span else ""
            out.append(f"• ~{who}{o['title']}~ ({d.strftime('%a %-d')}{when})")
    if data["pending_review"]:
        out += ["", f"_{data['pending_review']} item(s) waiting for review in Family Agent._"]
    return "\n".join(out)


INTRO_SYSTEM_PROMPT = FAMILY_RULES + "\n\n" + """You write a warm, very short heads-up (max 2 sentences, no greeting, \
no emoji spam) for a family WhatsApp group. Highlight the busiest day, anything unusual \
(early dismissal, closures) and the most urgent to-do.

Rules:
- Facts about the children (ages, school years/grades, classes, schools, activities) come ONLY \
from FAMILY CONTEXT. Never work out a child's school year, class or age from an agenda item.
- Keep all participants together for a shared booking and never move an item to a different child.
When mentioning a session, copy the full start–end time range exactly as shown and include
every participating child's preferred name.
Leave unnamed items unnamed. Omit ages and school years from the heads-up.
- Use the children's names exactly as written in FAMILY CONTEXT and Children.
- Do not invent anything that is not in the agenda."""


def build_intro_messages(text: str, settings: Settings, today: date) -> list[dict[str, str]]:
    children = f"Children: {', '.join(settings.children)}\n" if settings.children else ""
    user = (
        f"FAMILY CONTEXT:\n{settings.family_context.strip()}\n"
        f"{children}"
        f"\nTimezone: {settings.timezone}. Today is {today.isoformat()} ({today.strftime('%A')}).\n\n"
        f"AGENDA:\n{text}"
    )
    return [{"role": "system", "content": INTRO_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def llm_intro(llm: LLMClient, text: str, settings: Settings, today: date | None = None,
              attendees: set[str] | None = None) -> str | None:
    today = today or datetime.now(ZoneInfo(settings.timezone)).date()
    try:
        # Generous budget: with Qwen4 thinking on, reasoning tokens count against max_tokens.
        reply = llm.chat(build_intro_messages(text, settings, today), max_tokens=800)
        from .llm import _THINK_RE

        reply = _THINK_RE.sub("", reply).strip()
        return reply if reply and valid_intro(reply, text, pupils(settings), attendees) else None
    except Exception as e:
        log.warning("digest intro failed, sending without it: %s", e)
        return None


def build_digest(db: Database, settings: Settings, llm: LLMClient | None = None, today: date | None = None) -> tuple[str, dict]:
    today = today or datetime.now(ZoneInfo(settings.timezone)).date()
    data = collect(db, settings, today)
    text = render(data, settings, today)
    if settings.whatsapp.use_llm_summary and data["items"]:
        attendees = {name for item in data["items"] for name in split_names(item["child"])}
        intro = llm_intro(llm, text, settings, today, attendees) if llm else None
        # Give previews and incomplete model replies the same verified details.
        sessions = [o for o in data["items"] if o["kind"] == "event" and not o["all_day"] and o["end"]]
        if any(o["status"] == "proposed" or time_span(o) not in (intro or "") or (o["child"] and o["child"] not in (intro or ""))
               for o in sessions):
            intro = schedule_summary(sessions)
        if intro:
            text = render(data, settings, today, intro=f"_{intro}_")
    return text, data


def record(db: Database, settings: Settings, body: str, status: str, error: str | None, data: dict | None) -> None:
    db.execute(
        "INSERT INTO digests (sent_at, provider, target, body, status, error) VALUES (?, ?, ?, ?, ?, ?)",
        (utcnow(), settings.whatsapp.provider, settings.whatsapp.target, body, status, error),
    )
    if status == "sent" and data:
        now = utcnow()
        for o in data["items"]:
            db.update_obligation(o["id"], {"digested_at": now})
