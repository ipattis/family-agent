"""Display the times supplied by a source, without calendar placeholder durations."""
from __future__ import annotations

import re
from datetime import date, datetime

from .participants import join_names


def time_span(item: dict) -> str:
    if item["all_day"]:
        return ""
    start = datetime.fromisoformat(item["start"])
    text = start.strftime("%-I:%M %p")
    if item.get("end") and "T" in item["end"]:
        end = datetime.fromisoformat(item["end"])
        if end > start:
            fmt = "%-I:%M %p" if end.date() == start.date() else "%a %b %-d, %-I:%M %p"
            text += "–" + end.strftime(fmt)
    return text


def session_title(title: str) -> str:
    """A model may number sessions differently when rereading one booking."""
    return re.sub(r"\s+session\s+#?\d+$", "", title, flags=re.I)


def schedule_summary(items: list[dict], limit: int = 2) -> str:
    """Group repeated sessions only when the children, times and place agree."""
    groups: dict[tuple, list[str]] = {}
    for item in items:
        title = session_title(item["title"])
        key = (title, item.get("child"), time_span(item), item.get("location"), item.get("status") == "proposed")
        day = date.fromisoformat(item["start"][:10]).strftime("%a %b %-d")
        if item["all_day"] and item.get("end") and item["end"][:10] > item["start"][:10]:
            day += "–" + date.fromisoformat(item["end"][:10]).strftime("%a %b %-d")
        groups.setdefault(key, []).append(day)
    lines = []
    for (title, children, times, location, pending), days in list(groups.items())[:limit]:
        who = f" for {children}" if children else ""
        where = f" at {location}" if location else ""
        when = f", {times}" if times else ""
        review = " (needs review)" if pending else ""
        lines.append(f"{title}{who} on {join_names(days)}{when}{where}{review}.")
    return " ".join(lines)
