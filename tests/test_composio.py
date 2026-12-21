"""Exercise the real Google discovery clients against a local fake Composio API."""
import json
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from familyagent import calendar_sync, composio, gmail, google_auth
from familyagent.db import Database
from familyagent.engine import Engine
from familyagent.web.api import create_app

from .conftest import FakeLLM, b64, gmail_message
from .test_emailparse import ICS

EMAIL = "parent@example.com"
KEY = "test-project-key"
WEB = {"client_id": "123-family.apps.googleusercontent.com", "client_secret": "web-test-secret",
       "redirect_uris": [composio.GMAIL_REDIRECT], "project_id": "test-project"}


class Backend:
    def __init__(self):
        self.configs = {"ac_gmail": {
            "id": "ac_gmail", "auth_scheme": "OAUTH2", "is_composio_managed": False,
            "status": "ENABLED", "toolkit": {"slug": "gmail"},
            "credentials": {"scopes": ["https://www.googleapis.com/auth/gmail.readonly"]},
        }}
        self.connections = {}
        self.address = EMAIL
        self.status = "ACTIVE"
        self.calls = []
        self.fail = {}
        self.link_host = "connect.composio.dev"

    def __call__(self, request):
        assert request.url.host == "backend.composio.dev" and request.url.scheme == "https"
        assert request.url.path.startswith("/api/v3.1/")
        if request.headers["x-api-key"] != KEY:
            return httpx.Response(401, json={"message": "private upstream details"})
        path = request.url.path.removeprefix("/api/v3.1")
        body = json.loads(request.content or b"{}")
        if path == "/auth_configs":
            if request.method == "GET":
                return httpx.Response(200, json={"items": list(self.configs.values())})
            config = body["auth_config"]
            toolkit = body["toolkit"]["slug"]
            if toolkit == "gmail":
                assert config["type"] == "use_custom_auth" and config["authScheme"] == "OAUTH2"
                assert "auth_scheme" not in config
                assert config["credentials"] == {
                    "client_id": WEB["client_id"], "client_secret": WEB["client_secret"],
                    "scopes": "https://www.googleapis.com/auth/gmail.readonly",
                    "oauth_redirect_uri": composio.GMAIL_REDIRECT,
                }
            else:
                assert config["type"] == "use_composio_managed_auth"
                assert toolkit == "googlecalendar"
                assert config["credentials"] == {"scopes": ",".join(composio.SCOPES[toolkit])}
            cid = "ac_" + toolkit
            self.configs[cid] = {
                "id": cid, "auth_scheme": "OAUTH2", "is_composio_managed": toolkit == "googlecalendar", "status": "ENABLED",
                "toolkit": {"slug": toolkit}, "credentials": {"scopes": config["credentials"]["scopes"].split(",")},
            }
            return httpx.Response(201, json={"auth_config": self.configs[cid]})
        if path.startswith("/auth_configs/"):
            return httpx.Response(200, json=self.configs[path.split("/")[-1]])
        if path == "/connected_accounts/link":
            assert EMAIL not in str(body)
            cid = f"ca_{len(self.connections)+1}"
            config = self.configs[body["auth_config_id"]]
            self.connections[cid] = {
                "user_id": body["user_id"], "id": cid, "auth_config": config, "toolkit": config["toolkit"],
                "email": self.address, "experimental": {"account_type": "PRIVATE"},
                "requested_scopes": list(config["credentials"]["scopes"]), "requested_user_scopes": [],
                "state": {"val": {"scope": " ".join(config["credentials"]["scopes"])}},
            }
            return httpx.Response(201, json={"redirect_url": f"https://{self.link_host}/link/ln_1",
                                             "connected_account_id": cid})
        if path.startswith("/connected_accounts/"):
            return httpx.Response(200, json={**self.connections[path.split("/")[-1]], "status": self.status})
        assert path == "/tools/execute/proxy"
        self.calls.append(body)
        account = self.connections[body["connected_account_id"]]
        assert body["user_id"] == account["user_id"]
        url = urlsplit(body["endpoint"])
        assert all(set(p) == {"type", "name", "value"} and p["type"] == "query" for p in body["parameters"])
        params = {p["name"]: p["value"] for p in body["parameters"]}
        status = self.fail.get(url.path, 200)
        if status != 200:
            data = {"error": "private upstream details"}
        elif account["toolkit"]["slug"] == "gmail":
            assert url.hostname == "gmail.googleapis.com" and body["method"] == "GET"
            if url.path.endswith("/profile"):
                data = {"emailAddress": account["email"]}
            elif url.path.endswith("/messages"):
                if "q" not in params:
                    assert params["maxResults"] == "1" and params["fields"] == "messages(id),resultSizeEstimate"
                else:
                    assert "after:" in params["q"] and params["maxResults"]
                if params.get("pageToken"):
                    data = {"messages": [{"id": "m0"}]}
                else:
                    data = {"messages": [{"id": "m1"}], "nextPageToken": "page_2"}
            elif "/attachments/" in url.path:
                data = {"data": b64(ICS)}
            else:
                assert params["format"] == "full"
                attachment = {"mimeType": "text/calendar", "filename": "concert.ics",
                              "body": {"attachmentId": "att1", "size": len(ICS)}}
                data = gmail_message(url.path.split("/")[-1], "Fwd: session", "Details", extra_parts=[attachment])
        else:
            assert url.hostname == "www.googleapis.com"
            if url.path.endswith("/calendarList"):
                data = {"items": [{"id": account["email"], "primary": True, "summary": "Personal"},
                                  {"id": "fam@group.calendar.google.com", "summary": "Family"}]}
            elif body["method"] == "DELETE":
                data, status = None, 204
            else:
                assert body["body"]["extendedProperties"]["private"]["familyAgentId"]
                data = {"id": "event1", "status": "confirmed"}
        return httpx.Response(200, json={"status": status, "data": data, "headers": {}})


@pytest.fixture
def managed():
    backend = Backend()
    engine = Engine(Database(), llm_factory=lambda _: FakeLLM([]))
    engine.connections.client_factory = lambda key=None: composio.Client(key, httpx.MockTransport(backend))
    api = TestClient(create_app(engine, token="local"), headers={"Authorization": "Bearer local"})
    assert api.put("/api/composio/key", content=KEY, headers={"content-type": "text/plain"}).json() == {"ok": True}
    return engine, backend, api


def connect(api, toolkit="gmail", email=EMAIL):
    start = api.post("/api/composio/link", json={"toolkit": toolkit, "email": email})
    assert start.status_code == 200 and set(start.json()) == {"ticket", "url"}
    return api.post("/api/composio/check", json={"ticket": start.json()["ticket"]})


def test_key_auth_configs_and_history(managed):
    engine, backend, api = managed
    db = engine.db
    acc = db.add_account(EMAIL)
    db.execute("UPDATE accounts SET query='from:club',last_error='invalid_grant',last_scan_at='2026-12-19' WHERE id=?", (acc,))
    db.execute("INSERT INTO processed_messages VALUES (?, 'm', '2026-12-19',1,'subject','summary',NULL)", (acc,))
    assert api.get("/api/accounts").json()["has_composio_key"]
    assert api.put("/api/composio/key", content="wrong", headers={"content-type": "text/plain"}).status_code == 422
    assert connect(api).json() == {"connected": True, "email": EMAIL}
    acct = api.get("/api/accounts").json()["accounts"][0]
    assert acct["id"] == acc and acct["query"] == "from:club" and acct["last_scan_at"] == "2026-12-19"
    assert acct["composio_gmail"] and not acct["composio_calendar"] and not acct["last_error"]
    assert db.one("SELECT COUNT(*) FROM processed_messages")[0] == 1
    assert backend.configs["ac_gmail"]["credentials"]["scopes"] == ["https://www.googleapis.com/auth/gmail.readonly"]
    for path in ("accounts", "settings", "secrets", "status", "runs"):
        assert KEY not in api.get("/api/" + path).text
    assert "ca_1" not in api.get("/api/accounts").text
    assert KEY not in "".join(db._conn.iterdump())
    assert api.post("/api/composio/check", json={"ticket": "ca_1"}).status_code == 422


@pytest.mark.parametrize("scenario", ["missing", "managed", "full", "extra", "disabled", "ambiguous"])
def test_gmail_requires_a_unique_custom_read_only_config_before_consent(managed, scenario):
    engine, backend, api = managed
    engine.db.add_account(EMAIL)
    config = backend.configs["ac_gmail"]
    if scenario == "missing":
        backend.configs.clear()
    elif scenario == "managed":
        config["is_composio_managed"] = True
    elif scenario == "full":
        config["credentials"]["scopes"] = ["https://mail.google.com/"]
    elif scenario == "extra":
        config["credentials"]["user_scopes"] = ["https://www.googleapis.com/auth/gmail.send"]
    elif scenario == "disabled":
        config["status"] = "DISABLED"
    else:
        backend.configs["ac_other"] = {**config, "id": "ac_other"}
    failed = api.post("/api/composio/link", json={"toolkit": "gmail", "email": EMAIL})
    assert failed.status_code == 422 and "custom" in failed.json()["error"]
    assert not backend.connections and not engine.connections.lookup(EMAIL, "gmail")


def test_blocked_managed_configuration_is_ignored_and_custom_permissions_are_rechecked(managed):
    engine, backend, api = managed
    custom = backend.configs["ac_gmail"]
    backend.configs = {"blocked": {**custom, "id": "blocked", "is_composio_managed": True},
                       "ac_gmail": custom}
    assert connect(api).is_success
    assert backend.connections["ca_1"]["auth_config"]["id"] == "ac_gmail"
    n = len(backend.calls)
    custom["credentials"]["scopes"].append("https://www.googleapis.com/auth/gmail.modify")
    with pytest.raises(composio.ComposioError, match="permissions"):
        engine.gmail_factory(EMAIL)
    assert len(backend.calls) == n


@pytest.mark.parametrize("change", ["unexpected", "absent", "extra", "inconsistent", "missing_request"])
def test_gmail_grant_is_verified_before_any_message_request(managed, change):
    engine, backend, api = managed
    assert connect(api).is_success
    request = api.post("/api/composio/link", json={"toolkit": "gmail", "email": EMAIL}).json()
    account = backend.connections["ca_2"]
    if change == "unexpected":
        account["state"]["val"]["scope"] += " https://mail.google.com/"
    elif change == "absent":
        del account["state"]
    elif change == "extra":
        account["requested_user_scopes"] = ["https://www.googleapis.com/auth/gmail.send"]
    elif change == "inconsistent":
        account["data"] = {"scope": "https://mail.google.com/"}
    else:
        del account["requested_scopes"]
    n = len(backend.calls)
    failed = api.post("/api/composio/check", json={"ticket": request["ticket"]})
    assert failed.status_code == 422 and "read-only" in failed.text
    assert len(backend.calls) == n and engine.connections.lookup(EMAIL, "gmail").connection_id == "ca_1"


def test_custom_client_import_preserves_direct_and_calendar_and_checks_mail_before_switching(managed):
    engine, backend, api = managed
    backend.configs.clear()
    engine.db.add_account(EMAIL)
    direct = {"installed": {"client_id": "desktop.apps.googleusercontent.com", "client_secret": "local-only"}}
    assert api.put("/api/google/client", json=direct).is_success
    assert connect(api, "googlecalendar").is_success
    calendar = engine.connections.lookup(EMAIL, "googlecalendar")
    assert api.put("/api/google/client", json={"web": WEB}).status_code == 422
    result = api.put("/api/composio/gmail-client", json={"web": WEB})
    assert result.json() == {"ok": True}
    assert not backend.configs["ac_gmail"]["is_composio_managed"]
    assert not engine.connections.lookup(EMAIL, "gmail")
    assert api.put("/api/composio/gmail-client", json={"web": WEB}).status_code == 422
    assert google_auth.client_config() == direct
    assert WEB["client_secret"] not in "".join(engine.db._conn.iterdump())
    assert WEB["client_secret"] not in api.get("/api/accounts").text
    backend.fail["/gmail/v1/users/me/messages"] = 403
    assert connect(api).status_code == 422
    assert not engine.connections.lookup(EMAIL, "gmail")
    backend.fail.clear()
    assert connect(api).is_success
    assert engine.connections.lookup(EMAIL, "gmail").config_id == "ac_gmail"
    assert engine.connections.lookup(EMAIL, "googlecalendar") == calendar


@pytest.mark.parametrize("data", [
    {"installed": WEB}, {"web": {**WEB, "client_secret": ""}}, {"web": {**WEB, "client_id": "invalid"}},
    {"web": {**WEB, "redirect_uris": [composio.GMAIL_REDIRECT + ".example.org"]}},
    {"web": {**WEB, "redirect_uris": []}}, {"web": WEB, "installed": {}}, {},
])
def test_bad_web_client_rejected_before_upload(managed, data):
    engine, backend, api = managed
    backend.configs.clear()
    result = api.put("/api/composio/gmail-client", json=data)
    assert result.status_code == 422 and WEB["client_secret"] not in result.text
    assert not backend.configs and not backend.connections and not engine.db.accounts()


def test_multi_account_and_calendar_operations(managed):
    engine, backend, api = managed
    db = engine.db
    assert connect(api).is_success
    assert connect(api, "googlecalendar").is_success
    backend.address = "second@example.com"
    assert connect(api, email=backend.address).is_success
    assert len({c["user_id"] for c in backend.connections.values()}) == 3
    assert len(backend.configs) == 2
    for email, cid in [(EMAIL, "ca_1"), (backend.address, "ca_3")]:
        service = engine.gmail_factory(email)
        assert gmail.list_message_ids(service, "from:club after:2121", 2) == ["m1", "m0"]
        assert gmail.fetch_message(service, "m1").ics_events[0].summary == "Winter Concert"
        assert all(call["connected_account_id"] == cid for call in backend.calls[-5:])
    s = db.get_settings()
    s.calendar.account_email, s.calendar.calendar_id = EMAIL, "fam@group.calendar.google.com"
    db.save_settings(s)
    assert calendar_sync.list_calendars(engine.calendar_factory(EMAIL))[1]["id"] == s.calendar.calendar_id
    item = {"title": "Camp", "child": "Sam and Alex", "start_date": "2099-03-12",
            "start_time": "09:00", "end_time": "11:00"}
    r = api.post("/api/obligations", json=item).json()["obligation"]
    assert r["calendar_event_id"] == "event1"
    assert api.put(f"/api/obligations/{r['id']}", json={**item, "end_time": "12:00"}).is_success
    assert api.post(f"/api/obligations/{r['id']}/reject").is_success
    changes = [call for call in backend.calls if call["method"] != "GET"]
    assert [c["method"] for c in changes] == ["POST", "PATCH", "DELETE"]
    assert all(c["connected_account_id"] == "ca_2" for c in changes)
    assert changes[1]["body"]["end"]["dateTime"].endswith("12:00:00")
    assert not db.obligation(r["id"])["sync_error"]


@pytest.mark.parametrize("problem", ["owner", "config", "shared", "toolkit", "account", "expired", "link"])
def test_mismatch_and_failed_sign_in_do_not_replace_routes(managed, problem):
    engine, backend, api = managed
    assert connect(api).is_success
    if problem == "link":
        backend.link_host = "unrelated.example.com"
        assert api.post("/api/composio/link", json={"toolkit": "gmail", "email": EMAIL}).status_code == 422
    else:
        resp = api.post("/api/composio/link", json={"toolkit": "gmail", "email": EMAIL}).json()
        ticket = {"ticket": resp["ticket"]}
        backend.status = "INITIATED"
        assert api.post("/api/composio/check", json=ticket).json() == {"connected": False}
        backend.status = "ACTIVE"
        row = backend.connections["ca_2"]
        if problem == "owner":
            row["user_id"] = "anotherowner"
        if problem == "config":
            row["auth_config"] = {"id": "other", "is_composio_managed": True}
        if problem == "shared":
            row["experimental"]["account_type"] = "SHARED"
        if problem == "toolkit":
            row["toolkit"] = {"slug": "googlecalendar"}
        if problem == "account":
            row["email"] = "other@example.com"
        if problem == "expired":
            backend.status = "EXPIRED"
        result = api.post("/api/composio/check", json=ticket)
        assert result.status_code == 422
        if problem == "expired":
            assert "Existing connections are unchanged" in result.json()["error"]
            assert "Reconnect" not in result.text
            assert ticket["ticket"] not in engine.connections.pending
    assert engine.connections.lookup(EMAIL, "gmail").connection_id == "ca_1"


@pytest.mark.parametrize("suffix,code", [("", 503), ("/attachments/att1", 503), ("/attachments/att1", 401)])
def test_managed_failure_retry_and_no_raw_errors(managed, suffix, code):
    engine, backend, api = managed
    assert connect(api).is_success
    backend.fail["/gmail/v1/users/me/messages/m0" + suffix] = code
    result = engine.scan_all()
    assert result["errors"] == 1 and "private" not in json.dumps(result)
    assert not engine.db.query("SELECT * FROM processed_messages")
    assert not engine.db.accounts()[0]["last_scan_at"]
    backend.fail.clear()
    assert engine.scan_all()["messages"] == 2
    backend.status = "EXPIRED"
    failed = engine.scan_all()
    assert failed["errors"] == 1
    assert "Reconnect" in engine.db.accounts()[0]["last_error"]


def test_composio_keeps_explicit_nulls_for_all_day_changes_and_retries(managed):
    engine, backend, api = managed
    assert connect(api).is_success and connect(api, "googlecalendar").is_success
    s = engine.settings
    s.calendar.account_email, s.calendar.calendar_id = EMAIL, "primary"
    engine.db.save_settings(s)
    day = {"title": "Club party", "start_date": "2099-03-15"}
    timed = {**day, "start_time": "14:00", "end_time": "17:00"}
    oid = api.post("/api/obligations", json=day).json()["obligation"]["id"]
    assert backend.calls[-1]["body"]["start"] == {"date": day["start_date"]}
    backend.fail["/calendar/v3/calendars/primary/events/event1"] = 400
    assert api.put(f"/api/obligations/{oid}", json=timed).json()["sync_warning"]
    assert engine.db.obligation(oid)["needs_sync"]
    assert "private" not in engine.db.obligation(oid)["sync_error"]
    backend.fail.clear()
    assert engine.sync_calendar() == {"updated": 1, "created": 0, "deleted": 0, "errors": 0}
    update = backend.calls[-1]
    assert update["method"] == "PATCH" and update["endpoint"].endswith("/events/event1")
    for key, hour in (("start", "14:00"), ("end", "17:00")):
        assert update["body"][key] == {"date": None, "dateTime": f"2099-03-15T{hour}:00", "timeZone": s.timezone}
    assert not api.put(f"/api/obligations/{oid}", json=day).json()["sync_warning"]
    for key, date in (("start", "2099-03-15"), ("end", "2099-03-16")):
        assert backend.calls[-1]["body"][key] == {"date": date, "dateTime": None, "timeZone": None}
    assert engine.db.obligation(oid)["calendar_event_id"] == "event1"
    assert not engine.db.obligation(oid)["sync_error"]


def test_managed_calendar_failure_does_not_misreport_gmail_or_lose_changes(managed):
    engine, backend, api = managed
    assert connect(api).is_success and connect(api, "googlecalendar").is_success
    s = engine.settings
    s.calendar.account_email, s.calendar.calendar_id = EMAIL, "primary"
    engine.db.save_settings(s)
    oid = engine.db.insert_obligation({"title": "Concert", "start": "2099-03-15", "status": "approved"})
    backend.fail["/calendar/v3/users/me/calendarList"] = 401
    result = engine.scan_all()
    progress = engine.progress.snapshot()
    assert result["errors"] == result["calendar"]["errors"] == progress["counts"]["errors"] == 1
    assert progress["phase"] == "failed" and "Reconnect Calendar" in progress["error"]
    assert progress["finding_errors"] == 0 and result["messages"] == 2
    assert engine.db.accounts()[0]["last_error"] is None and engine.db.accounts()[0]["last_scan_at"]
    assert engine.db.obligation(oid)["needs_sync"] == 1
    assert api.get("/api/status").json()["last_scan"]["status"] == "error"
    backend.fail.clear()
    backend.fail["/calendar/v3/calendars/primary/events"] = 503
    result = engine.scan_all()
    assert result["errors"] == 1 and result["messages"] == 0
    assert engine.progress.snapshot()["phase"] == "failed"
    assert engine.db.obligation(oid)["needs_sync"] == 1
    assert api.post(f"/api/obligations/{oid}/approve").json()["sync_warning"]
    backend.fail.clear()
    result = engine.scan_all()
    assert result["calendar"]["created"] == 1 and result["errors"] == result["messages"] == 0
    assert not engine.db.obligation(oid)["needs_sync"]
    assert engine.progress.snapshot()["phase"] == "finished"


def test_transport_rejects_mail_mutations_and_cross_provider_requests(managed):
    engine, backend, api = managed
    assert connect(api).is_success
    transport = composio.GoogleTransport(engine.connections.client_factory(), engine.connections.lookup(EMAIL, "gmail"))
    for url, method in [
        ("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", "POST"),
        ("https://gmail.googleapis.com/gmail/v1/users/me/messages/m1", "DELETE"),
        ("https://www.googleapis.com/calendar/v3/users/me/calendarList", "GET"),
        ("https://other.example.com/gmail/v1/users/me/profile", "GET"),
    ]:
        with pytest.raises(composio.ComposioError):
            transport.request(url, method)
    assert len(backend.calls) == 2  # profile and message-list access checks only


def test_direct_switch_requires_verified_access(managed, monkeypatch):
    engine, _, api = managed
    assert connect(api).is_success
    monkeypatch.setattr(google_auth, "gmail_service", lambda _: None)
    assert api.post("/api/accounts/1/direct").status_code == 409
    assert engine.connections.lookup(EMAIL, "gmail")
    verified = engine.gmail_factory(EMAIL)
    monkeypatch.setattr(google_auth, "gmail_service", lambda _: verified)
    assert api.post("/api/accounts/1/direct").is_success
    assert not engine.connections.lookup(EMAIL, "gmail")
