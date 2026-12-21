"""Keep everyone on a shared booking together in the existing child label."""
from __future__ import annotations

import re
from datetime import datetime

from .config import Settings


def split_names(label: str | None) -> list[str]:
    """Read both existing 'A & B' labels and lists such as 'A, B and C'."""
    return [s.strip() for s in re.split(r"\s*(?:,|&|\band\b)\s*", label or "", flags=re.I) if s.strip()]


def join_names(names: list[str]) -> str | None:
    unique = list(dict.fromkeys(names))
    if len(unique) < 2:
        return unique[0] if unique else None
    return ", ".join(unique[:-1]) + " and " + unique[-1]


def aliases(settings: Settings) -> dict[str, str]:
    """Use the name before parentheses for display. Ignore ambiguous aliases."""
    matches: dict[str, set[str]] = {}
    for entry in settings.children:
        parts = [part.strip() for part in re.split(r"[()]", entry) if part.strip()]
        for part in parts:
            matches.setdefault(part.casefold(), set()).add(parts[0])
    return {key: next(iter(names)) for key, names in matches.items() if len(names) == 1}


def child_label(names: list[str], lookup: dict[str, str]) -> str | None:
    result = []
    for value in names:
        name = value.split("(", 1)[0].strip()
        if name:
            result.append(lookup.get(name.casefold(), name))
    return join_names(result)


_ATTENDEES = re.compile(r"^(?:participants?:|includes|booked for|registered for)\s+([^.\n;]+)", re.I)


def named_in_notes(notes: str, lookup: dict[str, str]) -> str | None:
    """Recover explicit attendee lists only, never a passing mention of a child."""
    match = _ATTENDEES.match(notes.strip())
    if not match:
        return None
    names = split_names(match[1])
    if not all(name.casefold() in lookup for name in names):
        return None
    return child_label(names, lookup)


_PARTICIPANT = re.compile(r"^[ \t]*(?:participant|player|attendee)[ \t]*:[ \t]*(.+)$", re.I | re.M)
_SESSION = re.compile(r"(\d{1,2} [a-z]+ \d{4})\s+(\d{1,2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2})", re.I)


def booked_sessions(body: str, lookup: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Recognize one named participant list followed by a dated session table.

    Do not spread names across separate bookings or other items in a forward.
    Return local start -> (end, participants) for exact session matches.
    """
    participants = list(_PARTICIPANT.finditer(body))
    if not participants or not lookup:
        return {}
    if re.search(r"\d{1,2}:\d{2}", body[participants[0].end():participants[-1].start()]):
        return {}
    names = []
    for match in participants:
        full = match[1].strip().casefold()
        if not full:
            return {}
        name = lookup.get(full) or lookup.get(full.split()[0])
        if not name:
            return {}
        names.append(name)
    label = join_names(names)
    if not label:
        return {}
    sessions = {}
    for day, start, end in _SESSION.findall(body[participants[-1].end():]):
        try:
            date = datetime.strptime(day, "%d %b %Y" if len(day.split()[1]) == 3 else "%d %B %Y").date()
            times = [datetime.strptime(t, "%H:%M").time().strftime("%H:%M") for t in (start, end)]
        except ValueError:
            continue
        if times[1] > times[0]:
            sessions[f"{date}T{times[0]}"] = (f"{date}T{times[1]}", label)
    return sessions
