from datetime import date

import pytest

from familyagent.digest import build_digest
from familyagent.event_text import time_span
from familyagent.extractor import fingerprint
from familyagent.participants import aliases, booked_sessions, named_in_notes
from familyagent.school import check_item, pupils

from .conftest import FakeLLM, gmail_message, ob
from .test_engine import make_engine
from .test_school import settings


BOOKING = """Forwarded message
Participant: Alex Example
Participant: Samuel Example
Total paid
Mon, 16 Mar 2099 09:00 - 11:00 Valley Sports Club
Wed, 18 Mar 2099 09:00 - 11:00 Valley Sports Club"""


def test_shared_booking_from_scan_through_calendar_and_summary():
    # An incomplete model reply loses a name and one end time.
    replies = [{"relevant": True, "summary": "Sports booking", "obligations": [
        ob("Tennis camp session 1", "2099-03-16T09:00", children=["Alex"]),
        ob("Tennis camp session 2", "2099-03-18T09:00", end="2099-03-18T11:00"),
    ]}]
    engine, db, _, cal, llm, sender = make_engine([gmail_message("m1", "Fwd: Camp", BOOKING)], replies)
    s = db.get_settings()
    s.children = settings().children
    s.family_context = settings().family_context
    s.whatsapp.use_llm_summary = True
    db.save_settings(s)
    assert engine.scan_all()["created"] == 2
    assert len(cal.events_store) == 2 and not sender.sent
    assert "registered sibling" in llm.prompts[0][0]["content"]
    for event in cal.events_store.values():
        assert event["summary"].startswith("Alex and Sam: Tennis camp")
        assert event["start"]["dateTime"].endswith("T09:00:00")
        assert event["end"]["dateTime"].endswith("T11:00:00")

    summary = db.one("SELECT summary FROM processed_messages")["summary"]
    assert "Alex and Sam" in summary and "9:00 AM–11:00 AM" in summary
    assert "Mar 16" in summary and "Mar 18" in summary
    # A missing or incomplete intro must not lose names or pickup times.
    for model in (None, FakeLLM(["Alex is at tennis at 9 AM."]), FakeLLM(["Alex has tennis 9:00 AM–11:00 AM."])):
        body, _ = build_digest(db, s, model, today=date(2099, 3, 15))
        assert body.count("Alex and Sam") == body.count("9:00 AM–11:00 AM") == 3
        assert "Samuel" not in body
    good = "Alex and Sam have tennis camp on Mar 16 and Mar 18, 9:00 AM–11:00 AM."
    body, _ = build_digest(db, s, FakeLLM([good]), today=date(2099, 3, 15))
    assert f"_{good}_" in body


def test_rescan_recognizes_source_even_when_the_model_returns_no_new_events():
    engine, db, _, cal, _, _ = make_engine(
        [gmail_message("m1", "Fwd: Camp", BOOKING), gmail_message("m2", "Fwd: School", "Term dates")],
        [
            {"obligations": [
                ob("Tennis camp session 1", "2099-03-16T09:00"),
                ob("Tennis camp session 2", "2099-03-18T09:00"),
            ]},
            {"obligations": [ob("First day of term", "2099-03-19", all_day=True, children=["Alex"])]},
            {"relevant": False, "summary": "Already known.", "obligations": []},
            {"relevant": False, "summary": "Nothing new.", "obligations": []},
        ],
    )
    s = engine.settings
    s.children = settings().children
    db.save_settings(s)
    assert engine.scan_all()["created"] == 3
    calls = list(cal.calls)
    db.execute("DELETE FROM processed_messages")
    result = engine.scan_all()
    assert result["messages"] == result["relevant"] == 2
    assert result["created"] == result["updated"] == result["cancelled"] == result["errors"] == 0
    assert all(item["relevant"] for item in engine.progress.snapshot()["recent"])
    assert cal.calls == calls
    booking, school = db.query("SELECT relevant,summary FROM processed_messages ORDER BY message_id")
    assert booking["relevant"] and school["relevant"]
    assert all(fact in booking["summary"] for fact in (
        "Alex and Sam", "Mar 16", "Mar 18", "9:00 AM–11:00 AM", "Already tracked",
    ))
    assert "Alex" in school["summary"] and "Mar 19" in school["summary"]
    assert engine.tracked_summary(db.add_account("other@example.com"), "m1", s) is None
    db.execute("UPDATE obligations SET status='rejected' WHERE message_id='m1'")
    assert engine.tracked_summary(db.accounts()[0]["id"], "m1", s) is None


def test_separate_bookings_and_aliases_are_not_combined():
    body = """Participant: Alex Example
Mon, 16 Mar 2099 09:00 - 11:00
Participant: Samuel Example
Wed, 18 Mar 2099 10:00 - 12:00"""
    assert booked_sessions(body, aliases(settings())) == {}
    replies = [{"relevant": True, "obligations": [
        ob("Tennis", "2099-03-16T09:00", end="2099-03-16T11:00", children=["Alex"]),
        ob("Tennis", "2099-03-18T10:00", end="2099-03-18T12:00", children=["Samuel", "Sam"]),
    ]}]
    engine, db, *_ = make_engine([gmail_message("m", "Two activities", body)], replies)
    db.save_settings(settings())
    engine.scan_all()
    assert [r["child"] for r in db.query("SELECT child FROM obligations ORDER BY start")] == ["Alex", "Sam"]
    assert fingerprint("Tennis", "2099-03-16", "Sam & Alex") == fingerprint("Tennis", "2099-03-16", "Alex and Sam")


def test_school_summary_keeps_child_and_dates_without_inventing_times():
    engine, db, *_ = make_engine([gmail_message("m1", "Fwd: Pre-school", "Term dates")], [
        {"summary": "School newsletter with term dates.", "obligations": [
            ob("First day of term", "2099-03-16", all_day=True, children=["Ava"]),
            ob("Spring break", "2099-04-13", end="2099-04-17", all_day=True, children=["Ava"]),
        ]},
    ])
    assert engine.scan_all()["created"] == 2
    summary = db.one("SELECT summary FROM processed_messages")["summary"]
    assert "Ava" in summary and "Mar 16" in summary and "Apr 13" in summary and "Apr 17" in summary
    assert "AM" not in summary and "PM" not in summary and "00:00" not in summary


def test_reread_recovers_shared_names_and_preserves_same_day_sessions():
    first = ob("Tennis session 1", "2099-03-16T09:00", end="2099-03-16T11:00")
    morning = {**first, "title": "Tennis", "children": ["Alex", "Sam"]}
    afternoon = {**morning, "start": "2099-03-16T14:00", "end": "2099-03-16T16:00"}
    engine, db, _, cal, *_ = make_engine(
        [gmail_message("m", "Fwd: booking", "Two sessions")],
        [{"obligations": sessions} for sessions in ([first], [morning, afternoon], [morning, afternoon])],
    )
    assert engine.scan_all()["created"] == 1
    db.execute("DELETE FROM processed_messages")
    result = engine.scan_all()
    assert result["created"] == result["updated"] == 1
    db.execute("DELETE FROM processed_messages")
    assert engine.scan_all()["created"] == 0
    assert len(cal.events_store) == 2
    assert cal.events_store["ev1"]["summary"] == "Alex and Sam: Tennis session 1"
    assert cal.events_store["ev2"]["start"]["dateTime"].endswith("14:00:00")
    assert cal.calls == [("insert", "ev1"), ("patch", "ev1"), ("insert", "ev2")]


def test_summary_uses_school_checked_names_and_marks_unconfirmed_bookings():
    engine, db, *_ = make_engine([gmail_message("m", "School", "Trip")], [
        {"obligations": [ob("Year 3 trip", "2099-03-16T09:00", end="2099-03-16T11:00",
                           organization="Oak Primary School", children=["Alex", "Sam"])]},
    ])
    s = settings()
    s.calendar.mode = "review"
    db.save_settings(s)
    engine.scan_all()
    summary = db.one("SELECT summary FROM processed_messages")["summary"]
    assert "Alex" in summary and "Sam" not in summary
    body, _ = build_digest(db, s, FakeLLM(["Alex has a trip 9:00 AM–11:00 AM."]), today=date(2099, 3, 15))
    assert "needs review" in body.splitlines()[1]


def test_named_notes_are_conservative_and_school_restrictions_still_apply():
    s = settings()
    assert named_in_notes("Includes Alex and Samuel. Registration paid.", aliases(s)) == "Alex and Sam"
    assert named_in_notes("Ask Alex and Sam if interested.", aliases(s)) is None
    assert named_in_notes("Includes Alex and another player.", aliases(s)) is None
    event = {"title": "Year 3 trip", "child": "Alex and Sam", "organization": "Oak Primary School"}
    assert check_item(event, pupils(s))["child"] == "Alex"
    assert check_item({**event, "title": "Club booking"}, pupils(s)) == {}
    s.children.append("Robin (Samuel)")
    assert "samuel" not in aliases(s)
    assert booked_sessions(BOOKING, aliases(s)) == {}


@pytest.mark.parametrize(("start", "end", "all_day", "expected"), [
    ("2099-03-16T09:00", "2099-03-16T11:00", False, "9:00 AM–11:00 AM"),
    ("2099-03-16T11:45", "2099-03-16T13:15", False, "11:45 AM–1:15 PM"),
    ("2099-03-16T23:00", "2099-03-17T01:00", False, "11:00 PM–Tue Mar 17, 1:00 AM"),
    ("2099-03-16T09:00", None, False, "9:00 AM"),
    ("2099-03-16T09:00", "2099-03-16T08:00", False, "9:00 AM"),
    ("2099-03-16", "2099-03-17", True, ""),
])
def test_time_ranges(start, end, all_day, expected):
    assert time_span({"start": start, "end": end, "all_day": all_day}) == expected
