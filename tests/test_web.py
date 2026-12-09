from fastapi.testclient import TestClient

from familyagent.db import Database
from familyagent.engine import Engine
from familyagent.web.app import create_app

from .conftest import FakeCalendar, FakeLLM, FakeSender


def client():
    db = Database()
    cal = FakeCalendar()
    eng = Engine(db, gmail_factory=lambda e: None, calendar_factory=lambda e: cal, llm_factory=lambda s: FakeLLM([]), whatsapp_factory=lambda s: FakeSender())
    return TestClient(create_app(eng)), db, cal


def test_pages_render():
    c, db, _ = client()
    db.add_account("parent@example.com")
    s = db.get_settings(); s.calendar.account_email = "parent@example.com"; db.save_settings(s)
    for path in ["/", "/obligations", "/obligations?status=past", "/accounts", "/calendar", "/whatsapp", "/settings", "/activity", "/obligations-new"]:
        r = c.get(path)
        assert r.status_code == 200, path
    assert "Family" in c.get("/calendar").text  # calendar list loaded


def test_host_and_origin_guards():
    c, *_ = client()
    assert c.get("/", headers={"host": "evil.example.com"}).status_code == 403
    r = c.post("/settings", data={"timezone": "UTC", "base_url": "http://x/v1", "model": "m"}, headers={"origin": "https://evil.example.com"})
    assert r.status_code == 403


def test_manual_obligation_and_calendar_sync():
    c, db, cal = client()
    s = db.get_settings(); s.calendar.account_email = "p@x"; s.calendar.calendar_id = "fam"; db.save_settings(s)
    r = c.post("/obligations/save", data={"title": "Dentist", "kind": "event", "start_date": "2099-01-05", "start_time": "15:30", "child": "Leo", "status": "approved"}, follow_redirects=False)
    assert r.status_code == 303
    row = db.query("SELECT * FROM obligations")[0]
    assert row["start"] == "2099-01-05T15:30" and row["calendar_event_id"] == "ev1"
    c.post(f"/obligations/{row['id']}/reject", data={"back": "//evil.com"}, follow_redirects=False)
    assert ("delete", "ev1") in cal.calls


def test_save_whatsapp_and_settings():
    c, db, _ = client()
    r = c.post("/whatsapp", data={"enabled": "1", "provider": "bridge", "target": "123@g.us|Family", "preset": "weekly", "time": "18:00", "weekday": "sun", "horizon_days": "10"}, follow_redirects=False)
    assert r.status_code == 303 and "err" not in r.headers["location"]
    w = db.get_settings().whatsapp
    assert (w.cron, w.target, w.target_name, w.horizon_days, w.enabled) == ("0 18 * * sun", "123@g.us", "Family", 10, True)
    bad = c.post("/whatsapp", data={"preset": "custom", "cron": "nope"}, follow_redirects=False)
    assert "err=" in bad.headers["location"]
    r = c.post("/settings", data={"timezone": "Europe/London", "children": "Ava, Leo", "base_url": "http://127.0.0.1:8080/v1", "model": "qwen4", "reasoning_effort": "off", "use_json_schema": "1"}, follow_redirects=False)
    s = db.get_settings()
    assert s.timezone == "Europe/London" and s.children == ["Ava", "Leo"] and s.llm.reasoning_effort == "off"
