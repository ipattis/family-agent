import json

import httpx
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


def test_try_model_key_without_replacing_working_credentials(monkeypatch):
    from familyagent.llm import LLMClient, MODEL_ACCESS_ERROR
    from familyagent.secrets import get_secret, set_secret

    c, db, _ = client()
    saved = db.get_settings().llm.model_dump()
    set_secret("llm_api_key", "saved-key")
    calls = []

    def handler(request):
        key = request.headers.get("authorization")
        calls.append((request.url.host, key, json.loads(request.content)["model"]))
        if key == "Bearer saved-key":
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true,"model":"demo"}'}}]})
        return httpx.Response(401, json={"error": "rejected credentials", "private": key})

    monkeypatch.setattr("familyagent.web.api.LLMClient",
                        lambda s, **kwargs: LLMClient(s, httpx.MockTransport(handler), **kwargs))
    response = c.post("/api/llm/test", json={"settings": saved, "api_key": " trial-key "})
    assert not response.json()["ok"] and response.json()["error"] == MODEL_ACCESS_ERROR
    assert "trial-key" not in response.text and calls[-1][1] == "Bearer trial-key"
    assert get_secret("llm_api_key") == "saved-key"
    assert c.post("/api/llm/test").json()["ok"]
    assert c.post("/api/llm/test", json={"settings": saved}).json()["ok"]
    other = {**saved, "base_url": "http://example.invalid/v1", "model": "new-model"}
    assert not c.post("/api/llm/test", json={"settings": other}).json()["ok"]
    assert calls[-1] == ("example.invalid", None, "new-model")
    assert db.get_settings().llm.model_dump() == saved


def test_model_access_error_points_to_settings_and_recovers_the_whole_queue():
    from familyagent.llm import LLMClient, MODEL_ACCESS_ERROR
    from familyagent.secrets import set_secret
    from .conftest import FakeGmail, gmail_message

    db = Database()
    configure_calendar(db)
    acct = db.add_account("p@x")
    gmail = FakeGmail([gmail_message(f"m{i}", "Newsletter", "No dates") for i in range(3)])

    def handler(request):
        if request.headers.get("authorization") != "Bearer restored":
            return httpx.Response(401, json={"error": "API key required", "detail": "private error details"})
        content = json.dumps({"relevant": False, "summary": "", "obligations": []})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    engine = Engine(db, gmail_factory=lambda _: gmail, calendar_factory=lambda _: FakeCalendar(),
                    llm_factory=lambda s: LLMClient(s.llm, httpx.MockTransport(handler)))
    c = TestClient(create_app(engine, token=TOKEN), headers=H)
    first = engine.scan_all()
    assert first["errors"] == 1 and "private error details" not in json.dumps(first)
    assert not db.query("SELECT * FROM processed_messages") and not db.account(acct)["last_scan_at"]
    assert c.get("/api/status").json()["problems"] == [{"section": "settings", "text": MODEL_ACCESS_ERROR}]
    p = c.get("/api/progress").json()
    assert p["phase"] == "failed" and p["finding_errors"] == 0 and p["calendar"]["errors"] == 0
    assert "Reconnect" not in p["error"] and "Local model" in p["error"]
    set_secret("llm_api_key", "restored")
    retry = engine.scan_all()
    assert retry["messages"] == 3 and retry["errors"] == 0
    assert db.one("SELECT COUNT(*) FROM processed_messages WHERE error IS NULL")[0] == 3
    assert not c.get("/api/status").json()["problems"]


def test_reconnect_clears_only_auth_warning_and_keeps_scan_history(monkeypatch):
    c, db, _ = client()
    email = "parent@example.com"
    acct = db.add_account(email)
    previous = "2026-04-01T12:00:00+00:00"
    db.execute("UPDATE accounts SET last_scan_at=?, last_error=? WHERE id=?",
               (previous, "invalid_grant: Token has been expired or revoked.", acct))
    db.execute("INSERT INTO processed_messages (account_id, message_id, processed_at) VALUES (?, 'm1', ?)",
               (acct, previous))

    def notices():
        return [p["text"] for p in c.get("/api/status").json()["problems"] if p["section"] == "accounts"]

    assert any(email in msg and "Reconnect" in msg for msg in notices())
    assert "Reconnect" in c.get("/api/accounts").json()["accounts"][0]["last_error"]
    c.get("/oauth/callback?error=access_denied")
    assert db.account(acct)["last_error"] is not None
    monkeypatch.setattr("familyagent.google_auth.finish_flow", lambda *_: email)
    assert "Scan Mail" in c.get("/oauth/callback?state=test").text
    assert not any(email in msg for msg in notices())
    assert db.account(acct)["last_error"] is None
    assert db.account(acct)["last_scan_at"] == previous
    assert db.one("SELECT message_id FROM processed_messages WHERE account_id=?", (acct,))["message_id"] == "m1"

    db.execute("UPDATE accounts SET last_error='Model offline' WHERE id=?", (acct,))
    c.get("/oauth/callback?state=test")
    assert db.account(acct)["last_error"] == "Model offline"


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
