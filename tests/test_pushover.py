import json
from datetime import datetime, timezone
from functools import partial
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from familyagent import pushover
from familyagent.db import Database
from familyagent.engine import Engine
from familyagent.secrets import delete_secret, get_secret, set_secret
from familyagent.web.api import create_app
from familyagent.whatsapp import make_sender

from .conftest import FakeSender

TOKEN, USER = "A1b" * 10, "U2c" * 10


def configured_db():
    db = Database()
    settings = db.get_settings()
    settings.timezone = "UTC"
    settings.whatsapp.enabled = True
    settings.whatsapp.target = "123@g.us"
    settings.whatsapp.use_llm_summary = False
    settings.whatsapp.push_provider = "pushover"
    settings.whatsapp.push_enabled = True
    db.save_settings(settings)
    set_secret(pushover.APP_TOKEN, TOKEN)
    set_secret(pushover.USER_KEY, USER)
    return db


def test_one_private_alert_after_all_whatsapp_chunks():
    db = configured_db()
    today = datetime.now(timezone.utc).date().isoformat()
    db.insert_obligation({"title": "Private booking " * 500, "start": today})
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"status": 1})

    transport = httpx.MockTransport(handler)
    engine = Engine(db, whatsapp_factory=lambda s: make_sender(s.whatsapp, transport=transport),
                    push_sender=partial(pushover.send, transport=transport))
    result = engine.send_digest()
    assert result["sent"] and result["push_sent"]
    assert len(calls) >= 3
    assert all(r.url.path == "/send" for r in calls[:-1])
    assert "Private booking" in "".join(json.loads(r.content)["text"] for r in calls[:-1])
    alert = calls[-1]
    assert alert.method == "POST" and str(alert.url) == "https://api.pushover.net/1/messages.json"
    assert parse_qs(alert.content.decode()) == {
        "token": [TOKEN], "user": [USER], "title": ["Family Agent"],
        "message": ["Your family digest is ready in WhatsApp."],
    }
    assert [(r["kind"], r["status"]) for r in db.query("SELECT * FROM runs ORDER BY id")] == [
        ("digest", "ok"), ("push", "ok"),
    ]


def test_no_alert_for_preview_skip_disabled_or_failed_send():
    db = configured_db()
    wa = FakeSender()
    alerts = []
    engine = Engine(db, whatsapp_factory=lambda s: wa, push_sender=lambda **kw: alerts.append(kw))
    s = db.get_settings()
    s.whatsapp.skip_if_empty = True
    db.save_settings(s)
    assert engine.preview_digest()
    assert engine.send_digest()["skipped"] == "nothing upcoming"
    s.whatsapp.enabled = False
    db.save_settings(s)
    assert engine.send_digest()["skipped"]
    assert not alerts and not wa.sent
    s.whatsapp.push_enabled = False
    db.save_settings(s)
    result = engine.send_digest(force=True)
    assert result["sent"] and "push_sent" not in result and not alerts
    s.whatsapp.push_enabled = True
    db.save_settings(s)

    def fail_send(target, text):
        raise RuntimeError("Bridge unavailable")

    wa.send = fail_send
    assert not engine.send_digest(force=True)["sent"]
    assert not alerts
    assert not db.query("SELECT * FROM runs WHERE kind='push'")


@pytest.mark.parametrize("failure, hint", [
    (httpx.Response(400, json={"status": 0, "errors": [TOKEN]}), "rejected"),
    (httpx.Response(200, json={"status": 0, "errors": [USER]}), "rejected"),
    (httpx.Response(429, text=TOKEN), "limit"),
    (httpx.Response(503, text=USER), "unavailable"),
    (httpx.Response(200, text=TOKEN), "unexpected"),
    (httpx.Response(200, json=[USER]), "unexpected"),
    (httpx.Response(307, headers={"location": "https://example.invalid/"}), "unexpected"),
    (httpx.ReadTimeout(TOKEN), "timed out"),
    (httpx.ConnectError(USER), "reach"),
    (RuntimeError(TOKEN), "Test Push"),
])
def test_failed_alert_keeps_whatsapp_success_and_redacts_credentials(failure, hint, caplog):
    db = configured_db()
    wa = FakeSender()
    requests = []

    def handler(request):
        requests.append(request)
        if isinstance(failure, Exception):
            raise failure
        return failure

    engine = Engine(db, whatsapp_factory=lambda s: wa,
                    push_sender=partial(pushover.send, transport=httpx.MockTransport(handler)))
    result = engine.send_digest(force=True)
    assert result["sent"] and result["push_sent"] is False and hint in result["push_error"]
    assert len(wa.sent) == len(requests) == 1
    assert [r["status"] for r in db.query("SELECT * FROM digests")] == ["sent"]
    runs = [dict(r) for r in db.query("SELECT * FROM runs ORDER BY id")]
    assert [r["status"] for r in runs] == ["ok", "error"]
    assert runs[1]["detail"] == result["push_error"]
    for key in (TOKEN, USER):
        assert key not in caplog.text + json.dumps(runs) + json.dumps(result)


@pytest.fixture
def push_api():
    db, wa, alerts = Database(), FakeSender(), []

    def handler(request):
        alerts.append(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"status": 1})

    engine = Engine(db, whatsapp_factory=lambda s: wa,
                    push_sender=partial(pushover.send, transport=httpx.MockTransport(handler)))
    c = TestClient(create_app(engine, token="test"), headers={"Authorization": "Bearer test"})
    return c, db, wa, alerts


def test_push_test_is_authenticated_and_does_not_save_or_post_to_whatsapp(push_api):
    c, db, wa, alerts = push_api
    test = "/api/pushover/test"
    assert c.post(test, headers={"Authorization": ""}).status_code == 401
    assert c.post(test, headers={"Origin": "https://example.com"}).status_code == 403
    assert c.post(test).is_error and not alerts
    assert c.post(test, json={"app_token": f" {TOKEN} ", "user_key": USER}).json()["ok"]
    assert "test" in alerts[0]["message"][0] and not wa.sent
    assert not get_secret(pushover.APP_TOKEN) and not get_secret(pushover.USER_KEY)
    assert not db.query("SELECT * FROM digests") and not db.query("SELECT * FROM runs")
    set_secret(pushover.APP_TOKEN, TOKEN)
    set_secret(pushover.USER_KEY, USER)
    assert c.post(test, json={"app_token": "T" * 30, "user_key": " "}).json()["ok"]
    assert alerts[-1]["token"] == ["T" * 30] and alerts[-1]["user"] == [USER]
    assert c.post(test).json()["ok"] and alerts[-1] == alerts[0]
    assert not wa.sent


def test_push_setup_and_disable_preserve_legacy_settings_and_secret_storage(push_api):
    c, db, wa, alerts = push_api
    settings = c.get("/api/settings").json()
    # A Pushover-only Mac client drops fields it doesn't understand.
    del settings["whatsapp"]["push_enabled"], settings["whatsapp"]["push_provider"]
    assert settings["whatsapp"]["pushover_enabled"] is False
    settings["whatsapp"]["pushover_enabled"] = True
    assert c.put("/api/settings", json=settings).status_code == 422
    assert not db.get_settings().whatsapp.push_enabled
    for name, value in [(pushover.APP_TOKEN, TOKEN), (pushover.USER_KEY, USER)]:
        assert c.put("/api/secrets", json={"name": name, "value": f" {value} "}).json()["ok"]
        invalid = c.put("/api/secrets", json={"name": name, "value": value + "!"})
        assert invalid.status_code == 422 and value not in invalid.text and get_secret(name) == value
        assert c.get("/api/secrets").json()[name] is True
        assert value not in c.get("/api/secrets").text
    assert c.put("/api/settings", json=settings).json()["whatsapp"]["pushover_enabled"]
    assert not alerts and not wa.sent
    del settings["whatsapp"]["pushover_enabled"]
    assert c.put("/api/settings", json=settings).json()["whatsapp"]["pushover_enabled"]
    assert c.post("/api/actions/digest").json()["push_sent"]
    assert len(wa.sent) == len(alerts) == 1 and "test" not in alerts[-1]["message"][0]
    settings["whatsapp"]["pushover_enabled"] = False
    assert not c.put("/api/settings", json=settings).json()["whatsapp"]["pushover_enabled"]
    assert c.post("/api/actions/digest").json()["sent"] and len(alerts) == 1
    for key in (USER, TOKEN):
        assert key not in db.one("SELECT json FROM settings")["json"]


def test_keychain_failure_is_private_and_missing_key_does_not_block_a_digest(push_api, monkeypatch):
    c, db, wa, alerts = push_api
    set_secret(pushover.APP_TOKEN, TOKEN)
    set_secret(pushover.USER_KEY, USER)
    settings = db.get_settings()
    settings.whatsapp.push_provider = "pushover"
    settings.whatsapp.push_enabled = True
    db.save_settings(settings)
    delete_secret(pushover.USER_KEY)
    result = c.post("/api/actions/digest").json()
    assert result["sent"] and "user key" in result["push_error"]
    assert len(wa.sent) == 1 and not alerts

    def unavailable(*args):
        raise RuntimeError(f"Private error {USER}")

    monkeypatch.setattr("familyagent.web.api.set_secret", unavailable)
    response = c.put("/api/secrets", json={"name": pushover.USER_KEY, "value": USER})
    assert response.is_error and "Keychain" in response.text and USER not in response.text
    monkeypatch.setattr(pushover, "get_secret", unavailable)
    response = c.post("/api/pushover/test")
    assert response.is_error and "Keychain" in response.text and USER not in response.text
    assert not alerts
