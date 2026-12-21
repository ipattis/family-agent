import json
from datetime import date

from google.auth.exceptions import RefreshError

from familyagent.db import Database
from familyagent.engine import Engine

from .conftest import FakeCalendar, FakeGmail, FakeLLM, FakeSender, gmail_message, ob


def make_engine(messages, replies, mode="auto"):
    db = Database()
    s = db.get_settings()
    s.calendar.account_email = "parent@example.com"
    s.calendar.calendar_id = "fam@group.calendar.google.com"
    s.calendar.mode = mode
    s.children = ["Ava", "Leo"]
    s.whatsapp.enabled = True
    s.whatsapp.target = "123@g.us"
    s.whatsapp.use_llm_summary = False
    db.save_settings(s)
    db.add_account("parent@example.com")
    gmail, cal, llm, wa = FakeGmail(messages), FakeCalendar(), FakeLLM(replies), FakeSender()
    eng = Engine(db, gmail_factory=lambda e: gmail, calendar_factory=lambda e: cal, llm_factory=lambda s: llm, whatsapp_factory=lambda s: wa)
    return eng, db, gmail, cal, llm, wa


FUTURE = "2099-03-10"


def test_auto_threshold_ignores_slider_roundoff_only():
    messages = [gmail_message("m1", "Fwd: Term dates", "Dates for the new term")]
    replies = [{"relevant": True, "obligations": [
        ob("First day", FUTURE, confidence=0.90),
        ob("School trip", "2099-03-11", confidence=0.89999),
        ob("Last day", "2099-03-12", confidence=0.95),
    ]}]
    eng, db, _, cal, *_ = make_engine(messages, replies)
    settings = db.get_settings()
    settings.calendar.auto_confidence_threshold = 0.9000000000000001
    db.save_settings(settings)
    eng.scan_all()
    assert [r["status"] for r in db.query("SELECT status FROM obligations ORDER BY start")] == [
        "approved", "proposed", "approved",
    ]
    assert len(cal.events_store) == 2


def test_expired_sign_in_counts_one_failure_and_skips_same_calendar():
    eng, db, *_ = make_engine([], [])

    def expired(email):
        raise RefreshError("invalid_grant: Token has been expired or revoked.", {"error": "invalid_grant"})

    eng.gmail_factory = eng.calendar_factory = expired
    result = eng.scan_all()
    p = eng.progress.snapshot()
    assert p["phase"] == "failed" and p["finding_errors"] == 1
    assert p["counts"]["errors"] == result["errors"] == 1
    assert p["counts"]["messages"] == result["messages"] == 0
    assert "Reconnect" in p["error"] and "parent@example.com" in p["error"]
    assert "Reconnect" in result["calendar"]["skipped"]
    assert db.accounts()[0]["last_scan_at"] is None
    run = db.one("SELECT * FROM runs WHERE kind='scan'")
    assert run["status"] == "error" and json.loads(run["detail"]) == result


def test_failed_mail_search_does_not_hide_other_accounts_or_block_calendar():
    eng, db, gmail, cal, *_ = make_engine(
        [gmail_message("m1", "Concert", "Music night")],
        [{"relevant": True, "obligations": [ob("Concert", FUTURE)]}],
    )
    db.add_account("second@example.com")

    def service(email):
        if email == "second@example.com":
            raise TimeoutError("Gmail timed out")
        return gmail

    eng.gmail_factory = service
    result = eng.scan_all()
    p = eng.progress.snapshot()
    assert p["finding_errors"] == result["errors"] == 1
    assert result["messages"] == result["calendar"]["created"] == len(cal.events_store) == 1
    assert "timed out" in p["error"] and "Reconnect" not in p["error"]
    assert db.accounts()[0]["last_scan_at"] and db.accounts()[1]["last_scan_at"] is None


def test_rejected_sign_in_during_fetch_retries_after_reconnect():
    msgs = [gmail_message("m1", "Hello", "Welcome"), gmail_message("m2", "Fwd: Trip", "School trip")]
    eng, db, gmail, cal, *_ = make_engine(msgs, [
        {"relevant": False, "obligations": []},
        {"relevant": True, "obligations": [ob("Trip", FUTURE)]},
    ])
    gmail.messages_by_id["m2"] = RefreshError("invalid_grant: Token has been expired or revoked.")
    result = eng.scan_all()
    assert result["messages"] == 2 and result["errors"] == 1
    assert eng.progress.snapshot()["finding_errors"] == 0
    assert [r["message_id"] for r in db.query("SELECT * FROM processed_messages")] == ["m1"]
    assert "Reconnect" in db.accounts()[0]["last_error"] and db.accounts()[0]["last_scan_at"] is None
    gmail.messages_by_id["m2"] = msgs[1]
    result = eng.scan_all()
    assert result["messages"] == 1 and result["errors"] == 0
    assert len(cal.events_store) == 1
    assert db.accounts()[0]["last_error"] is None and db.accounts()[0]["last_scan_at"]


def test_unavailable_direct_gmail_attachment_retries_the_message(monkeypatch):
    from .conftest import _Exec, b64
    from .test_emailparse import ICS

    part = {"mimeType": "text/calendar", "filename": "concert.ics", "body": {"attachmentId": "a1", "size": len(ICS)}}
    message = gmail_message("m1", "Fwd: Concert", "See attached", extra_parts=[part])
    eng, db, inbox, *_ = make_engine([message], [])
    responses = iter([TimeoutError("Download timed out"), {"data": b64(ICS)}])

    class Attachments:
        def get(self, **kwargs):
            return _Exec(next(responses))

    monkeypatch.setattr(inbox, "attachments", Attachments, raising=False)
    assert eng.scan_all()["errors"] == 1
    assert db.accounts()[0]["last_scan_at"] is None
    assert not db.query("SELECT * FROM processed_messages")
    result = eng.scan_all()
    assert result["errors"] == 0 and result["messages"] == 1
    assert db.one("SELECT error FROM processed_messages")["error"] is None


def test_scan_creates_and_syncs_then_cancel_deletes():
    msgs = [gmail_message("m1", "Practice", "Practice Tuesday 5pm")]
    replies = [{"relevant": True, "summary": "practice", "obligations": [
        ob("Soccer practice", f"{FUTURE}T17:00", child="Ava", location="Field 3", confidence=0.9),
        ob("Bake sale signup", FUTURE, kind="deadline", all_day=True, confidence=0.5, action_required="Sign up"),
    ]}]
    eng, db, gmail, cal, llm, wa = make_engine(msgs, replies)
    res = eng.scan_all()
    assert res["created"] == 2 and res["calendar"]["created"] == 1
    rows = {r["title"]: r for r in db.query("SELECT * FROM obligations")}
    assert rows["Soccer practice"]["status"] == "approved" and rows["Soccer practice"]["calendar_event_id"] == "ev1"
    assert rows["Bake sale signup"]["status"] == "proposed" and rows["Bake sale signup"]["calendar_event_id"] is None
    ev = cal.events_store["ev1"]
    assert ev["summary"] == "Ava: Soccer practice"
    assert ev["start"] == {"dateTime": f"{FUTURE}T17:00:00", "timeZone": "America/New_York"}
    assert ev["extendedProperties"]["private"]["familyAgentId"] == str(rows["Soccer practice"]["id"])
    assert "after:" in gmail.queries[0]

    # second scan: message already processed -> no LLM call
    eng.scan_all()
    assert len(llm.prompts) == 1

    # a cancellation email referencing the existing id
    gmail.messages_by_id["m2"] = gmail_message("m2", "Cancelled", "Practice cancelled")
    pid = rows["Soccer practice"]["id"]
    llm.replies.append({"relevant": True, "summary": "cancel", "obligations": [ob("Soccer practice", f"{FUTURE}T17:00", action="cancel", existing_id=pid, child="Ava")]})
    res = eng.scan_all()
    assert res["cancelled"] == 1 and ("delete", "ev1") in cal.calls
    assert db.obligation(pid)["status"] == "cancelled"
    # known obligations were offered to the model
    assert f"id={pid}" in llm.prompts[1][1]["content"]


def test_update_moves_event_and_duplicates_are_merged():
    msgs = [gmail_message("m1", "Concert", "Concert Dec 17 6:30")]
    replies = [{"relevant": True, "summary": "", "obligations": [ob("Winter concert", f"{FUTURE}T18:30", child="Leo")]}]
    eng, db, gmail, cal, llm, wa = make_engine(msgs, replies)
    eng.scan_all()
    oid = db.query("SELECT id FROM obligations")[0]["id"]
    # duplicate from another email -> no new row
    gmail.messages_by_id["m2"] = gmail_message("m2", "Reminder", "Reminder: concert")
    llm.replies.append({"relevant": True, "summary": "", "obligations": [ob("Winter Concert", f"{FUTURE}T18:30", child="Leo")]})
    # time change
    gmail.messages_by_id["m3"] = gmail_message("m3", "Time change", "Concert now 7pm")
    llm.replies.append({"relevant": True, "summary": "", "obligations": [ob("Winter concert", f"{FUTURE}T19:00", child="Leo", action="update", existing_id=oid)]})
    res = eng.scan_all()
    assert res["updated"] == 1
    assert db.one("SELECT COUNT(*) n FROM obligations")["n"] == 1
    assert cal.events_store["ev1"]["start"]["dateTime"] == f"{FUTURE}T19:00:00"


def test_follow_up_changes_all_day_to_timed_and_back_on_same_calendar_event():
    eng, db, gmail, cal, llm, _ = make_engine(
        [gmail_message("m1", "Club party", "Party on Saturday")],
        [{"obligations": [ob("Club party", FUTURE, all_day=True)]}],
    )
    assert eng.scan_all()["calendar"]["created"] == 1
    oid = db.one("SELECT id FROM obligations")["id"]
    event = cal.events_store["ev1"]
    assert event["start"] == {"date": FUTURE}
    event["colorId"] = "9"
    gmail.messages_by_id["m2"] = gmail_message("m2", "Re: Club party", "2 to 5 PM")
    llm.replies.append({"obligations": [
        ob("Club party", f"{FUTURE}T14:00", end=f"{FUTURE}T17:00", action="update", existing_id=oid),
    ]})
    assert eng.scan_all()["calendar"] == {"created": 0, "updated": 1, "deleted": 0, "errors": 0}
    assert event["start"] == {"dateTime": f"{FUTURE}T14:00:00", "timeZone": eng.settings.timezone}
    assert event["end"] == {"dateTime": f"{FUTURE}T17:00:00", "timeZone": eng.settings.timezone}
    assert event["transparency"] == "opaque"
    gmail.messages_by_id["m3"] = gmail_message("m3", "Re: Club party", "Now all day on Sunday")
    llm.replies.append({"obligations": [
        ob("Club party", "2099-03-11", all_day=True, action="update", existing_id=oid),
    ]})
    assert eng.scan_all()["calendar"]["updated"] == 1
    assert event["start"] == {"date": "2099-03-11"} and event["end"] == {"date": "2099-03-12"}
    assert event["colorId"] == "9" and event["transparency"] == "transparent"
    assert db.obligation(oid)["end"] is None and not db.obligation(oid)["needs_sync"]
    assert cal.calls == [("insert", "ev1"), ("patch", "ev1"), ("patch", "ev1")]


def test_review_mode_and_user_deleted_event():
    msgs = [gmail_message("m1", "Game", "Game Saturday")]
    replies = [{"relevant": True, "summary": "", "obligations": [ob("Game", f"{FUTURE}T09:00", confidence=0.99)]}]
    eng, db, gmail, cal, llm, wa = make_engine(msgs, replies, mode="review")
    eng.scan_all()
    row = db.query("SELECT * FROM obligations")[0]
    assert row["status"] == "proposed" and not cal.calls
    db.update_obligation(row["id"], {"status": "approved", "needs_sync": 1})
    eng.sync_calendar()
    assert cal.calls == [("insert", "ev1")]
    # user deletes in Google Calendar, then an update arrives
    cal.events_store.clear()
    db.update_obligation(row["id"], {"location": "Park", "needs_sync": 1})
    eng.sync_calendar()
    assert db.obligation(row["id"])["status"] == "rejected"


def test_llm_down_does_not_mark_processed():
    from familyagent.llm import LLMError

    msgs = [gmail_message("m1", "x", "y")]
    eng, db, gmail, cal, llm, wa = make_engine(msgs, [])

    def boom(*a, **k):
        raise LLMError("down")

    llm.chat = boom
    res = eng.scan_all()
    assert "account_errors" in res
    assert db.one("SELECT COUNT(*) n FROM processed_messages")["n"] == 0
    assert db.accounts()[0]["last_scan_at"] is None


def test_digest_sends_and_records():
    eng, db, *_, wa = make_engine([], [])
    db.insert_obligation({"title": "Piano", "kind": "event", "start": f"{date.today().isoformat()}T16:00", "all_day": 0, "child": "Ava",
                          "status": "approved", "confidence": 1, "action_required": "Bring music book"})
    res = eng.send_digest()
    assert res["sent"]
    target, text = wa.sent[0]
    assert target == "123@g.us"
    assert "Ava: Piano" in text and "Bring music book" in text
    assert db.one("SELECT status FROM digests")["status"] == "sent"


def test_scan_progress_live_and_finished():
    msgs = [gmail_message("m1", "Practice", "Practice Tuesday 5pm"), gmail_message("m2", "Newsletter", "Fun month!")]
    replies = [
        {"relevant": True, "summary": "practice", "obligations": [ob("Soccer practice", f"{FUTURE}T17:00", child="Ava")]},
        {"relevant": False, "summary": "newsletter", "obligations": []},
    ]
    eng, db, gmail, cal, llm, wa = make_engine(msgs, replies)
    assert eng.progress.snapshot()["phase"] == "idle"

    seen = []
    real_chat = llm.chat

    def watching_chat(*a, **k):
        seen.append(eng.progress.snapshot())  # what the app would see while the model reads
        return real_chat(*a, **k)

    llm.chat = watching_chat
    eng.scan_all()

    first, second = seen
    assert first["running"] and first["phase"] == "reading" and first["current_step"] == "reading"
    assert first["account"] == "parent@example.com" and (first["account_index"], first["account_count"]) == (1, 1)
    assert (first["message_index"], first["message_count"]) == (0, 2)
    assert first["current_subject"] in ("Practice", "Newsletter") and first["current_since"]
    assert second["message_index"] == 1 and second["counts"]["messages"] == 1

    done = eng.progress.snapshot()
    assert not done["running"] and done["phase"] == "finished" and done["finished_at"]
    assert done["counts"] == {"messages": 2, "relevant": 1, "created": 1, "updated": 0, "cancelled": 0, "errors": 0}
    assert done["calendar"]["created"] == 1 and done["current_subject"] is None
    assert [r["subject"] for r in done["recent"]] == ["Newsletter", "Practice"]  # newest first
    assert done["recent"][1]["created"] == 1 and done["recent"][0]["relevant"] is False
    assert done["run_id"] == db.one("SELECT id FROM runs WHERE kind='scan' ORDER BY id DESC LIMIT 1")["id"]


def test_scan_progress_reports_model_down():
    from familyagent.llm import LLMError

    eng, db, gmail, cal, llm, wa = make_engine([gmail_message("m1", "x", "y")], [])

    def boom(*a, **k):
        raise LLMError("model server down")

    llm.chat = boom
    result = eng.scan_all()
    p = eng.progress.snapshot()
    assert p["phase"] == "failed" and not p["running"]
    assert p["finding_errors"] == 0 and result["errors"] == 1
    assert "model server down" in p["error"] and p["counts"]["errors"] == 1
    assert p["recent"][0]["error"] == "model server down"


def test_digest_intro_gets_family_context():
    eng, db, *_, llm, wa = make_engine([], [])
    s = db.get_settings()
    s.whatsapp.use_llm_summary = True
    s.children = ["Monty", "Dougie"]
    s.family_context = "Monty is in Year 3 (class 3W). Dougie is in Year 1 (Robins). Dougie is NOT in Year 3 or 4."
    db.save_settings(s)
    db.insert_obligation({"title": "Year 3 trip", "kind": "event", "start": f"{date.today().isoformat()}T09:00", "all_day": 0,
                          "child": "Monty", "status": "approved", "confidence": 1})
    llm.replies.append("<think>busy</think>Monty's Year 3 trip is today.")
    assert eng.send_digest()["sent"]
    system, user = llm.prompts[-1][0]["content"], llm.prompts[-1][1]["content"]
    assert "ONLY" in system and "never move an item to a different child" in system
    assert "Dougie is NOT in Year 3 or 4" in user
    assert "Children: Monty, Dougie" in user
    from datetime import datetime
    from zoneinfo import ZoneInfo
    assert f"Today is {datetime.now(ZoneInfo(s.timezone)).date().isoformat()}" in user
    assert "Monty: Year 3 trip" in user  # the agenda keeps the stored child label
    assert "_Monty's Year 3 trip is today._" in wa.sent[0][1]
