"""Push obligations to a Google Calendar (create / patch / delete)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta

from googleapiclient.errors import HttpError

from .config import Settings
from .db import Database, utcnow

log = logging.getLogger(__name__)

APP_KEY = "familyAgentId"


def list_calendars(service) -> list[dict]:
    out, token = [], None
    while True:
        resp = service.calendarList().list(pageToken=token, minAccessRole="writer").execute()
        out += [
            {"id": c["id"], "summary": c.get("summaryOverride") or c.get("summary", c["id"]), "primary": c.get("primary", False)}
            for c in resp.get("items", [])
        ]
        token = resp.get("nextPageToken")
        if not token:
            return out


def event_title(ob: sqlite3.Row | dict, settings: Settings) -> str:
    title = ob["title"]
    if ob["kind"] == "deadline" and not title.lower().startswith("due"):
        title = f"Due: {title}"
    if settings.calendar.prefix_child_name and ob["child"]:
        title = f"{ob['child']}: {title}"
    if ob["status"] == "cancelled":
        title = f"CANCELLED - {title}"
    return title


def build_event(
    ob: sqlite3.Row | dict, settings: Settings, account_email: str | None = None, *, for_patch: bool = False
) -> dict:
    tz = settings.timezone
    if ob["all_day"]:
        start_d = date.fromisoformat(ob["start"][:10])
        end_d = date.fromisoformat(ob["end"][:10]) if ob["end"] else start_d
        start = {"date": start_d.isoformat()}
        end = {"date": (end_d + timedelta(days=1)).isoformat()}  # Google's end date is exclusive
    else:
        sdt = datetime.fromisoformat(ob["start"])
        edt = datetime.fromisoformat(ob["end"]) if ob["end"] else None
        if edt is None or edt <= sdt:
            edt = sdt + timedelta(minutes=30 if ob["kind"] != "event" else 60)
        start = {"dateTime": sdt.isoformat(timespec="seconds"), "timeZone": tz}
        end = {"dateTime": edt.isoformat(timespec="seconds"), "timeZone": tz}

    if for_patch:
        # Google merges nested fields on PATCH. Clear the previous format
        # explicitly so start/end never contain both date and dateTime.
        for boundary in (start, end):
            if ob["all_day"]:
                boundary.update(dateTime=None, timeZone=None)
            else:
                boundary["date"] = None

    lines = []
    if ob["action_required"]:
        lines.append(f"ACTION: {ob['action_required']}")
    if ob["notes"]:
        lines.append(ob["notes"])
    if ob["organization"]:
        lines.append(f"Organization: {ob['organization']}")
    src = []
    if ob["source_subject"]:
        src.append(f"Email: {ob['source_subject']}")
    if ob["source_from"]:
        src.append(f"From: {ob['source_from']}")
    if ob["thread_id"]:
        user = account_email or "0"
        src.append(f"https://mail.google.com/mail/u/{user}/#all/{ob['thread_id']}")
    if src:
        lines += ["", *src]
    lines.append("\n(Added by Family Agent)")

    body: dict = {
        "summary": event_title(ob, settings),
        "description": "\n".join(lines),
        "start": start,
        "end": end,
        "extendedProperties": {"private": {APP_KEY: str(ob["id"])}},
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": m} for m in settings.calendar.reminder_minutes[:5]],
        },
    }
    if ob["location"]:
        body["location"] = ob["location"]
    if ob["all_day"] or ob["kind"] != "event":
        body["transparency"] = "transparent"  # don't block the day as busy
    elif for_patch:
        body["transparency"] = "opaque"  # a newly timed event should block its time slot
    return body


def _is_gone(e: HttpError) -> bool:
    return getattr(e, "status_code", None) in (404, 410) or getattr(e.resp, "status", None) in (404, 410)


def sync_pending(db: Database, settings: Settings, service, account_email: str | None = None) -> dict:
    cal_id = settings.calendar.calendar_id
    stats = {"created": 0, "updated": 0, "deleted": 0, "errors": 0}
    if not cal_id:
        return stats
    rows = db.query("SELECT * FROM obligations WHERE needs_sync = 1 ORDER BY start")
    events = service.events()
    for ob in rows:
        try:
            ev_id, ob_cal = ob["calendar_event_id"], ob["calendar_id"]
            on_this_cal = bool(ev_id) and ob_cal == cal_id
            remove = ob["status"] == "rejected" or (
                ob["status"] == "cancelled" and settings.calendar.delete_on_cancel
            )
            if remove:
                if on_this_cal:
                    try:
                        events.delete(calendarId=cal_id, eventId=ev_id).execute()
                    except HttpError as e:
                        if not _is_gone(e):
                            raise
                    stats["deleted"] += 1
                db.update_obligation(ob["id"], {"needs_sync": 0, "calendar_event_id": None, "sync_error": None, "synced_at": utcnow()})
                continue
            if ob["status"] == "proposed":
                continue  # waiting for review
            if ob["status"] == "cancelled" and not on_this_cal:
                db.update_obligation(ob["id"], {"needs_sync": 0})
                continue
            body = build_event(ob, settings, account_email, for_patch=on_this_cal)
            if on_this_cal:
                try:
                    res = events.patch(calendarId=cal_id, eventId=ev_id, body=body).execute()
                    if res.get("status") == "cancelled":
                        raise _UserDeleted()
                    stats["updated"] += 1
                except (HttpError, _UserDeleted) as e:
                    if isinstance(e, HttpError) and not _is_gone(e):
                        raise
                    # The user deleted it in Calendar: respect that, don't recreate it.
                    db.update_obligation(ob["id"], {"status": "rejected", "needs_sync": 0, "calendar_event_id": None, "sync_error": "Deleted in Google Calendar"})
                    continue
            else:
                res = events.insert(calendarId=cal_id, body=body).execute()
                stats["created"] += 1
            db.update_obligation(
                ob["id"],
                {"calendar_event_id": res["id"], "calendar_id": cal_id, "needs_sync": 0, "sync_error": None, "synced_at": utcnow()},
            )
        except Exception as e:  # keep going; record the error on the row
            log.exception("calendar sync failed for obligation %s", ob["id"])
            stats["errors"] += 1
            db.update_obligation(ob["id"], {"sync_error": str(e)[:500]})
    return stats


class _UserDeleted(Exception):
    pass
