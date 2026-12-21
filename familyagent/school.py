"""Conservative checks for explicit school years in free-text family settings."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Settings
from .participants import join_names, split_names

FAMILY_RULES = """FAMILY CONTEXT is authoritative for each child's age, school, class and school year.
Age and school year are separate facts. Never infer one from the other or advance them yourself.
The Children field lists names and aliases. Match each item's school and eligible years
independently against FAMILY CONTEXT. Earlier obligations may have incorrect child labels.
Never ask parents to check a year group already given in FAMILY CONTEXT."""


@dataclass(frozen=True)
class Pupil:
    name: str
    year: int
    school: str


# Only accept direct statements, not guesses, exclusions or future enrolment.
_PROFILE = re.compile(
    r"^([\w'-]+)(?:\s+is)?(?:\s+age[d]?\s+\d+)?[, ]+(?:in )?year (\d{1,2})\b"
    r"(?: at ([\w' -]+))?\s*(?=$|[.,;(])", re.I,
)
_GROUP = re.compile(r"\byears?\s+(\d{1,2})(?:\s*(and|or|&|/|[-–]|to)\s*(?:year )?(\d{1,2}))?\b", re.I)
_CHECK = re.compile(
    r"(?:check|confirm|verify)\s+(?:(?:if|whether)\s+)?(?:[\w'’()-]+\s+){0,2}"
    r"(?:in\s+)?year(?: group|s?\s+\d+(?:\s+(?:or|and)\s+\d+)?)"
    r"(?: applies)?(?: before attending)?[.!?]?", re.I,
)


def pupils(settings: Settings) -> dict[str, Pupil]:
    """Index unambiguous statements by name and configured parenthesized alias."""
    found: dict[str, set[Pupil]] = {}
    for line in re.split(r"[\n;]|(?<=\.)\s+", settings.family_context):
        match = _PROFILE.match(line.strip())
        if match:
            name, year, school = match.groups()
            pupil = Pupil(name, int(year), (school or "").strip().casefold())
            found.setdefault(name.casefold(), set()).add(pupil)
    for entry in settings.children:
        names = [part.strip().casefold() for part in re.split(r"[()]", entry) if part.strip()]
        matches = set().union(*(found.get(n, set()) for n in names))
        for key in [*names, entry.casefold()]:
            found.setdefault(key, set()).update(matches)
    return {key: next(iter(values)) for key, values in found.items() if len(values) == 1}


def _years(match: re.Match) -> set[int]:
    first, join, last = match.groups()
    a, b = int(first), int(last or first)
    return set(range(a, b + 1)) if (join or "").lower() in ("-", "–", "to") else {a, b}


def check_item(item: dict, roster: dict[str, Pupil]) -> dict:
    """Return changes only. Never change stored rows while rendering an agenda."""
    names = split_names(item.get("child"))
    if len(names) > 1:
        # Apply the same school-year rules to each sibling. A combined label
        # must not let an explicit restriction slip through.
        eligible = []
        changes = {}
        for name in names:
            fixes = check_item({**item, "child": name}, roster)
            if fixes.get("status") == "proposed":
                return {"child": None, "status": "proposed"}
            if corrected := fixes.pop("child", name):
                eligible.append(corrected)
            changes.update(fixes)
        if eligible != names:
            changes["child"] = join_names(eligible)
        return changes
    pupil = roster.get((item.get("child") or "").strip().casefold())
    if not pupil:
        return {}
    action = item.get("action_required") or ""
    changes = {}
    if _CHECK.fullmatch(action.strip()):
        changes["action_required"] = None

    title, notes = item["title"], item.get("notes") or ""
    org = (item.get("organization") or "").casefold()
    same_school = pupil.school and org in (pupil.school, pupil.school + " school")
    if same_school and re.search(r"\b(?:for the whole school|whole[- ]school (?:finishes|closure|early finish))\b",
                                 f"{title} {notes}", re.I):
        changes["child"] = None
        return changes

    # A passing mention in notes (e.g. siblings in Year 4) is not an audience.
    group = _GROUP.match(title)
    if group:
        if re.match(r"\s*(?:,|\+|and\b|or\b|&|/|to\b|[-–]\s*\d)", title[group.end():], re.I):
            return changes  # incomplete list or open-ended range
    else:
        group = _GROUP.match(notes)
        if not group or not re.match(r"\s+only\b", notes[group.end():], re.I):
            return changes
    years = _years(group)
    if pupil.year in years:
        return changes

    matches = {p for p in roster.values() if p.year in years and p.school == pupil.school}
    if same_school and len(matches) == 1:
        changes["child"] = matches.pop().name
    else:
        changes.update(child=None, status="proposed")
    return changes


def valid_intro(text: str, agenda: str, roster: dict[str, Pupil], attendees: set[str] | None = None) -> bool:
    """Omit speculative year checks and unsupported school-year or age claims."""
    for sentence in re.split(r"[.!?\n]", text):
        if re.search(r"\b(?:check|confirm|verify)\b.*\byears?\b", sentence, re.I):
            return False
        if re.search(r"\baged? \d+|\b\d+[ -]years?[ -]old", sentence, re.I):
            return False
        named = {p for key, p in roster.items() if re.search(rf"\b{re.escape(key)}\b", sentence, re.I)}
        if any((p.name not in attendees if attendees is not None else f"{p.name}:" not in agenda) for p in named):
            return False
        for group in _GROUP.finditer(sentence):
            if not named or any(p.year not in _years(group) for p in named):
                return False
    return True
