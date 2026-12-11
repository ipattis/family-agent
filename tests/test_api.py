import json

from fastapi.testclient import TestClient

from familyagent.db import Database
from familyagent.engine import Engine
from familyagent.web.api import api_token, create_app

from .conftest import FakeCalendar, FakeLLM, FakeSender

TOKEN = "test-token"
H = {"Authorization": f"Bearer {TOKEN}"}


def client():
    db = Database()
    cal = FakeCalendar()
    eng = Engine(db, gmail_factory=lambda e: None, calendar_factory=lambda e: cal,
                 llm_factory=lambda s: FakeLLM([]), whatsapp_factory=lambda s: FakeSender())
    return TestClient(create_app(eng, token=TOKEN), headers=H), db, cal


def configure_calendar(db):
    s = db.get_settings()
    s.calendar.account_email = "p@x"
    s.calendar.calendar_id = "fam"
    db.save_settings(s)


def test_token_required_and_guards():
    c, *_ = client()
    assert c.get("/api/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/api/status", headers={"host": "evil.example.com"}).status_code == 403
    assert c.get("/api/status", headers={"origin": "http://127.0.0.1:8765"}).status_code == 403
    assert c.get("/healthz", headers={"Authorization": ""}).status_code == 200


def test_api_token_file_is_private(isolated_home):
    t = api_token()
    assert len(t) > 30 and api_token() == t
    assert oct((isolated_home / "api_token").stat().st_mode & 0o777) == "0o600"


def test_status_lists_setup_problems():
    c, db, _ = client()
    st = c.get("/api/status").json()
    sections = {p["section"] for p in st["problems"]}
    assert {"accounts", "calendar"} <= sections and st["review_count"] == 0


def test_obligation_crud_and_calendar():
    c, db, cal = client()
    configure_calendar(db)
    r = c.post("/api/obligations", json={"title": "Dentist", "start_date": "2099-01-05", "start_time": "15:30", "child": "Leo"})
    assert r.status_code == 200, r.text
    ob = r.json()["obligation"]
    assert ob["start"] == "2099-01-05T15:30" and ob["on_calendar"] and ob["all_day"] is False
    r = c.put(f"/api/obligations/{ob['id']}", json={"title": "Dentist", "start_date": "2099-01-05", "child": "Leo"})
    assert r.json()["obligation"]["all_day"] is True
    assert c.post(f"/api/obligations/{ob['id']}/reject").json()["obligation"]["status"] == "rejected"
    assert ("delete", "ev1") in cal.calls
    assert c.post("/api/obligations", json={"title": "x", "start_date": "nope"}).status_code == 422
    assert c.post("/api/obligations/999/approve").status_code == 404
    assert c.get("/api/obligations?status=rejected").json()[0]["id"] == ob["id"]
    assert c.get("/api/obligations?status=bogus").status_code == 400


def test_approve_all():
    c, db, cal = client()
    configure_calendar(db)
    for t in ("A", "B"):
        c.post("/api/obligations", json={"title": t, "start_date": "2099-02-01", "status": "proposed"})
    assert c.get("/api/status").json()["review_count"] == 2
    assert c.post("/api/obligations/approve-all").json()["approved"] == 2
    assert len(cal.events_store) == 2


def test_settings_roundtrip_and_validation():
    c, db, _ = client()
    s = c.get("/api/settings").json()
    s["timezone"] = "Europe/London"
    s["children"] = ["Ava", "Leo"]
    s["whatsapp"]["cron"] = "0 18 * * sun"
    s["llm"]["reasoning_effort"] = "off"
    r = c.put("/api/settings", json=s)
    assert r.status_code == 200, r.text
    saved = db.get_settings()
    assert saved.timezone == "Europe/London" and saved.children == ["Ava", "Leo"] and saved.llm.reasoning_effort == "off"
    s["whatsapp"]["cron"] = "every day"
    assert c.put("/api/settings", json=s).status_code == 422
    s["whatsapp"]["cron"] = "0 7 * * *"
    s["timezone"] = "Mars/Olympus"
    assert c.put("/api/settings", json=s).status_code == 422
    s["timezone"] = "UTC"
    s["llm"]["reasoning_effort"] = "max"
    r = c.put("/api/settings", json=s)
    assert r.status_code == 422 and "reasoning_effort" in r.json()["error"]


def test_cron_next_and_secrets_and_whatsapp():
    c, *_ = client()
    assert len(c.get("/api/cron/next", params={"cron": "0 7 * * *"}).json()["next"]) == 3
    assert c.get("/api/cron/next", params={"cron": "x"}).json()["valid"] is False
    assert c.put("/api/secrets", json={"name": "llm_api_key", "value": "k"}).json()["ok"]
    assert c.get("/api/secrets").json()["llm_api_key"] is True
    assert c.put("/api/secrets", json={"name": "google:x", "value": "k"}).status_code == 400
    assert c.get("/api/whatsapp/status").json()["connected"] is True
    assert c.get("/api/whatsapp/chats").json()[0]["id"] == "123@g.us"
    assert "Family agenda" in c.get("/api/digest/preview").json()["text"]


def test_accounts_and_google_client():
    c, db, _ = client()
    acct = db.add_account("parent@example.com")
    data = c.get("/api/accounts").json()
    assert data["has_oauth_client"] is False and data["accounts"][0]["scan_enabled"] is True
    assert c.post("/api/google/auth-url", json={}).status_code == 409
    bad = c.put("/api/google/client", content=b'{"nope": 1}')
    assert bad.status_code == 422
    good = json.dumps({"installed": {"client_id": "x.apps.googleusercontent.com", "client_secret": "s",
                                     "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                                     "token_uri": "https://oauth2.googleapis.com/token"}})
    assert c.put("/api/google/client", content=good).json()["ok"]
    url = c.post("/api/google/auth-url", json={"login_hint": "parent@example.com"}).json()["url"]
    assert "redirect_uri=http%3A%2F%2F127.0.0.1" in url and "login_hint=parent" in url
    r = c.patch(f"/api/accounts/{acct}", json={"query": "from:school.org", "scan_enabled": False})
    assert r.json()["query"] == "from:school.org" and r.json()["scan_enabled"] is False
    assert c.get("/api/calendars").json() == []  # no calendar account chosen yet
    assert c.delete(f"/api/accounts/{acct}").json()["ok"]
    # oauth callback is a plain page (no token), errors are escaped
    page = c.get("/oauth/callback", params={"error": "<script>"}, headers={"Authorization": ""})
    assert page.status_code == 200 and "<script>" not in page.text


def test_progress_endpoint():
    c, db, _ = client()
    p = c.get("/api/progress").json()
    assert p["phase"] == "idle" and p["running"] is False and p["recent"] == []
    assert set(p["counts"]) == {"messages", "relevant", "created", "updated", "cancelled", "errors"}
