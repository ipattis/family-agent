import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from urllib.parse import parse_qs

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient

from familyagent import ntfy, pushover
from familyagent.db import Database
from familyagent.engine import Engine
from familyagent.secrets import SERVICE, delete_secret, get_secret, set_secret
from familyagent.web.api import create_app
from familyagent.whatsapp import make_sender

from .conftest import FakeSender


@pytest.fixture
def phone_api(monkeypatch):
    db, wa, calls = Database(), FakeSender(), []

    def handler(request):
        calls.append(request)
        if request.url.host == "api.pushover.net":
            return httpx.Response(200, json={"status": 1})
        return httpx.Response(200, json={"event": "message", "topic": json.loads(request.content)["topic"]})

    transport = httpx.MockTransport(handler)
    for module in (ntfy, pushover):
        monkeypatch.setattr(module, "send", partial(module.send, transport=transport))
    engine = Engine(db, whatsapp_factory=lambda s: wa)
    client = TestClient(create_app(engine, token="test"), headers={"Authorization": "Bearer test"})
    return client, db, wa, calls


def test_defaults_and_topic_setup_are_private_and_do_not_enable_alerts(phone_api, caplog):
    c, db, wa, calls = phone_api
    caplog.set_level(logging.DEBUG)
    settings = c.get("/api/settings").json()
    assert settings["whatsapp"]["push_provider"] == "ntfy"
    assert settings["whatsapp"]["push_enabled"] is False
    assert settings["whatsapp"]["pushover_enabled"] is False
    assert c.put("/api/settings", json=settings).is_success
    for path in ("/api/ntfy/topic", "/api/ntfy/test"):
        assert c.post(path, headers={"Authorization": ""}).status_code == 401
        assert c.post(path, headers={"Origin": "https://example.com"}).status_code == 403
        assert c.post(path, headers={"Host": "example.com"}).status_code == 403
        assert c.get(path).is_error
    assert c.put("/api/secrets", json={"name": ntfy.TOPIC, "value": "public"}).is_error
    assert get_secret(ntfy.TOPIC) is None
    response = c.post("/api/ntfy/topic")
    assert response.headers["cache-control"] == "no-store"
    topic = response.json()["topic"]
    assert re.fullmatch(r"[a-f0-9]{32}", topic)
    assert get_secret(ntfy.TOPIC) == topic
    assert c.post("/api/ntfy/topic").json() == {"topic": topic}
    assert not calls
    # Neither the caller nor a saved Pushover draft can override the recipient or text.
    test = c.post("/api/ntfy/test", json={"topic": "other", "message": "private", "app_token": "secret"})
    assert test.json() == {"ok": True}
    assert len(calls) == 1 and calls[0].method == "POST"
    assert str(calls[0].url) == "https://ntfy.sh/"
    assert json.loads(calls[0].content) == {
        "topic": topic, "title": "Family Agent", "message": "This is a test notification from Family Agent.",
    }
    assert not wa.sent and not db.query("SELECT * FROM runs") and not db.query("SELECT * FROM digests")
    assert c.get("/api/settings").json() == settings
    result = c.post("/api/actions/digest").json()
    assert result["sent"] and "push_sent" not in result and len(calls) == 1
    for path in ("settings", "secrets", "status", "runs", "digests"):
        assert topic not in c.get("/api/" + path).text
    assert topic not in caplog.text + db.one("SELECT json FROM settings")["json"]


def test_enabling_generates_once_and_provider_switches_never_double_send(phone_api):
    c, db, wa, calls = phone_api
    settings = c.get("/api/settings").json()
    draft = settings["whatsapp"]
    draft["push_enabled"] = True
    response = c.put("/api/settings", json=settings)
    assert response.is_success
    topic = get_secret(ntfy.TOPIC)
    assert topic and topic not in response.text and not calls
    assert c.post("/api/ntfy/topic").json()["topic"] == topic
    assert c.post("/api/actions/digest").json()["push_sent"]
    assert len(calls) == 1 and json.loads(calls[0].content)["topic"] == topic

    draft["push_provider"] = "other"
    assert c.put("/api/settings", json=settings).status_code == 422
    draft["push_provider"] = "pushover"
    assert c.put("/api/settings", json=settings).status_code == 422
    assert db.get_settings().whatsapp.push_provider == "ntfy"
    set_secret(pushover.APP_TOKEN, "a" * 30)
    set_secret(pushover.USER_KEY, "u" * 30)
    # Testing a different service must leave scheduled delivery alone.
    assert c.post("/api/pushover/test").json()["ok"]
    assert db.get_settings().whatsapp.push_provider == "ntfy"
    assert c.put("/api/settings", json=settings).json()["whatsapp"]["pushover_enabled"]
    assert c.post("/api/actions/digest").json()["push_sent"]
    assert parse_qs(calls[-1].content.decode())["user"] == ["u" * 30]
    assert c.post("/api/ntfy/test").json()["ok"]
    assert db.get_settings().whatsapp.push_provider == "pushover"
    draft["push_provider"] = "ntfy"
    assert c.put("/api/settings", json=settings).is_success
    assert c.post("/api/actions/digest").json()["push_sent"]
    assert [r.url.host for r in calls] == [
        "ntfy.sh", "api.pushover.net", "api.pushover.net", "ntfy.sh", "ntfy.sh",
    ]
    assert len(wa.sent) == 3 and get_secret(pushover.APP_TOKEN) == "a" * 30
    assert json.loads(calls[-1].content)["topic"] == topic
    assert len(db.query("SELECT * FROM runs WHERE kind='push' AND status='ok'")) == 3
    draft["push_enabled"] = False
    assert c.put("/api/settings", json=settings).is_success
    assert "push_sent" not in c.post("/api/actions/digest").json()
    assert len(calls) == 5 and get_secret(ntfy.TOPIC) == topic
    assert topic not in db.one("SELECT json FROM settings")["json"] + c.get("/api/runs").text


@pytest.mark.parametrize("legacy", [None, False, True])
def test_database_upgrade_and_legacy_saves_preserve_the_active_provider(phone_api, legacy):
    c, db, _, calls = phone_api
    old = {} if legacy is None else {"pushover_enabled": legacy}
    db.execute("INSERT INTO settings (id, json) VALUES (1, ?)", (json.dumps({"whatsapp": old}),))
    settings = c.get("/api/settings").json()
    draft = settings["whatsapp"]
    assert draft["push_enabled"] is bool(legacy)
    assert draft["push_provider"] == ("pushover" if legacy else "ntfy")
    assert not get_secret(ntfy.TOPIC)
    if legacy:
        set_secret(pushover.APP_TOKEN, "x" * 30)
        set_secret(pushover.USER_KEY, "y" * 30)
        assert c.post("/api/actions/digest").json()["push_sent"]
        assert calls[-1].url.host == "api.pushover.net"
    draft.update(push_enabled=True, push_provider="ntfy")
    assert c.put("/api/settings", json=settings).is_success
    for old_client in ({}, {"pushover_enabled": False}):
        response = c.put("/api/settings", json={"whatsapp": {**old_client, "horizon_days": 3}})
        assert response.is_success
        saved = db.get_settings().whatsapp
        assert saved.push_enabled and saved.push_provider == "ntfy" and saved.horizon_days == 3
    assert c.post("/api/actions/digest").json()["push_sent"]
    assert calls[-1].url.host == "ntfy.sh"


def test_ntfy_follows_all_chunks_and_skips_failed_and_empty_digests(caplog):
    db, calls = Database(), []
    s = db.get_settings()
    s.timezone = "UTC"
    s.whatsapp.enabled = s.whatsapp.push_enabled = s.whatsapp.skip_if_empty = True
    s.whatsapp.use_llm_summary = False
    s.whatsapp.target = "private@g.us"
    db.save_settings(s)
    topic = ntfy.topic(create=True)
    caplog.set_level(logging.DEBUG)

    def handler(request):
        calls.append(request)
        if request.url.host == "127.0.0.1":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"event": "message", "topic": topic})

    transport = httpx.MockTransport(handler)
    engine = Engine(db, whatsapp_factory=lambda s: make_sender(s.whatsapp, transport=transport),
                    push_sender=partial(ntfy.send, transport=transport))
    assert engine.preview_digest() and engine.send_digest()["skipped"] and not calls
    today = datetime.now(timezone.utc).date().isoformat()
    db.insert_obligation({"title": "Private school event " * 400, "start": today})
    assert engine.send_digest()["push_sent"]
    assert len(calls) >= 3 and all(r.url.path == "/send" for r in calls[:-1])
    assert str(calls[-1].url) == "https://ntfy.sh/"
    assert json.loads(calls[-1].content) == {
        "topic": topic, "title": "Family Agent", "message": "Your family digest is ready in WhatsApp.",
    }
    assert topic not in caplog.text
    assert db.one("SELECT detail FROM runs WHERE kind='push'")["detail"] == "ntfy accepted the digest alert."
    calls.clear()

    def fail_second_chunk(request):
        calls.append(request)
        return httpx.Response(200 if len(calls) == 1 else 503, json={})

    transport = httpx.MockTransport(fail_second_chunk)
    assert not engine.send_digest()["sent"]
    assert len(calls) == 2 and all(r.url.path == "/send" for r in calls)
    assert len(db.query("SELECT * FROM runs WHERE kind='push'")) == 1


@pytest.mark.parametrize("failure,hint", [
    (400, "rejected"), (307, "rejected"), (429, "limit"), (503, "unavailable"),
    ("malformed", "unexpected"), ("wrong-topic", "unexpected"), ("wrong-event", "unexpected"),
    (httpx.ReadTimeout, "timed out"), (httpx.ConnectError, "reach"), (RuntimeError, "Test Push"),
])
def test_failed_ntfy_preserves_whatsapp_and_never_echoes_topic(failure, hint, caplog):
    db, wa, calls = Database(), FakeSender(), []
    s = db.get_settings()
    s.whatsapp.push_enabled = True
    db.save_settings(s)
    topic = ntfy.topic(create=True)
    caplog.set_level(logging.DEBUG)

    def handler(request):
        calls.append(request)
        if isinstance(failure, int):
            return httpx.Response(failure, text=topic)
        if failure == "malformed":
            return httpx.Response(200, text=topic)
        if failure == "wrong-topic":
            return httpx.Response(200, json={"event": "message", "topic": "elsewhere"})
        if failure == "wrong-event":
            return httpx.Response(200, json={"event": "open", "topic": topic})
        raise failure(topic)

    engine = Engine(db, whatsapp_factory=lambda s: wa,
                    push_sender=partial(ntfy.send, transport=httpx.MockTransport(handler)))
    result = engine.send_digest(force=True)
    assert result["sent"] and result["push_sent"] is False and hint in result["push_error"]
    assert len(wa.sent) == len(calls) == 1
    assert [r["status"] for r in db.query("SELECT * FROM digests")] == ["sent"]
    runs = [dict(r) for r in db.query("SELECT * FROM runs ORDER BY id")]
    assert [r["status"] for r in runs] == ["ok", "error"]
    assert runs[-1]["detail"] == result["push_error"]
    assert topic not in caplog.text + json.dumps(result) + json.dumps(runs)


def test_lost_topic_never_silently_changes_delivery(phone_api):
    c, db, wa, calls = phone_api
    assert c.put("/api/settings", json={"whatsapp": {"push_enabled": True}}).is_success
    delete_secret(ntfy.TOPIC)
    result = c.post("/api/actions/digest").json()
    assert result["sent"] and not result["push_sent"] and "ntfy topic" in result["push_error"]
    assert len(wa.sent) == 1 and not calls and not get_secret(ntfy.TOPIC)
    assert c.post("/api/ntfy/test").is_error
    set_secret(ntfy.TOPIC, "invalid or guessable topic")
    assert c.post("/api/ntfy/topic").is_error and c.post("/api/ntfy/test").is_error and not calls
    assert "guessable" not in c.get("/api/runs").text


def test_concurrent_setup_uses_one_keychain_entry(monkeypatch, isolated_home):
    monkeypatch.delenv("FAMILYAGENT_SECRET_BACKEND")
    writes = []
    store = {}

    def save(service, name, value):
        writes.append((service, name))
        store[service, name] = value

    monkeypatch.setattr(keyring, "get_password", lambda service, name: store.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", save)
    with ThreadPoolExecutor(max_workers=8) as pool:
        topics = list(pool.map(lambda _: ntfy.topic(create=True), range(24)))
    assert writes == [(SERVICE, "ntfy_topic")]
    assert set(topics) == {store[SERVICE, "ntfy_topic"]} == {ntfy.topic()}
    assert not (isolated_home / "secrets.json").exists()


@pytest.mark.parametrize("problem", ["read", "write", "no-op"])
def test_keychain_failure_never_falls_back_or_enables_alerts(phone_api, monkeypatch, isolated_home, caplog, problem):
    c, db, _, calls = phone_api
    monkeypatch.delenv("FAMILYAGENT_SECRET_BACKEND")

    def fail(*args):
        raise RuntimeError("private keychain error")

    monkeypatch.setattr(keyring, "get_password", fail if problem == "read" else lambda *args: None)
    monkeypatch.setattr(keyring, "set_password", fail if problem == "write" else lambda *args: None)
    for response in (c.post("/api/ntfy/topic"), c.put("/api/settings", json={"whatsapp": {"push_enabled": True}})):
        assert response.status_code == 422 and "Keychain" in response.text
        assert "private keychain error" not in response.text + caplog.text
    assert not calls and not db.get_settings().whatsapp.push_enabled
    assert not (isolated_home / "secrets.json").exists()
