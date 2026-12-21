import base64
import itertools
import json

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILYAGENT_HOME", str(tmp_path))
    monkeypatch.setenv("FAMILYAGENT_SECRET_BACKEND", "file")
    return tmp_path


def b64(s: str | bytes) -> str:
    if isinstance(s, str):
        s = s.encode()
    return base64.urlsafe_b64encode(s).decode().rstrip("=")


def gmail_message(mid, subject, body, sender="Coach <coach@westsidefc.org>", date="Mon, 7 Dec 2026 09:00:00 -0500", thread=None, extra_parts=()):
    return {
        "id": mid,
        "threadId": thread or f"t-{mid}",
        "snippet": body[:50],
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "To", "value": "parent@example.com"},
                {"name": "Date", "value": date},
            ],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": b64(body), "size": len(body)}},
                {"mimeType": "text/html", "body": {"data": b64(f"<p>{body}</p>")}},
                *extra_parts,
            ],
        },
    }


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class FakeGmail:
    def __init__(self, messages):
        self.messages_by_id = {m["id"]: m for m in messages}
        self.queries = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, userId, q, maxResults, pageToken=None):
        self.queries.append(q)
        return _Exec({"messages": [{"id": i} for i in reversed(list(self.messages_by_id))]})

    def get(self, userId, id, format):
        return _Exec(self.messages_by_id[id])

    def getProfile(self, userId):
        return _Exec({"emailAddress": "parent@example.com", "messagesTotal": 1})


class FakeCalendar:
    def __init__(self):
        self.events_store = {}
        self.calls = []
        self._ids = itertools.count(1)

    def events(self):
        return self

    def calendarList(self):
        return self

    def list(self, pageToken=None, minAccessRole=None):
        return _Exec({"items": [{"id": "fam@group.calendar.google.com", "summary": "Family"}, {"id": "parent@example.com", "summary": "Me", "primary": True}]})

    def insert(self, calendarId, body):
        eid = f"ev{next(self._ids)}"
        self.events_store[eid] = {**body, "id": eid, "status": "confirmed"}
        self.calls.append(("insert", eid))
        return _Exec(self.events_store[eid])

    def patch(self, calendarId, eventId, body):
        self.calls.append(("patch", eventId))
        ev = self.events_store.get(eventId)
        if ev is None:
            return _Exec({"id": eventId, "status": "cancelled"})
        # Calendar PATCH merges start/end one field at a time. Sending a
        # new time cannot implicitly remove an existing all-day date.
        merged = dict(body)
        for key in ("start", "end"):
            if key in body:
                merged[key] = {k: v for k, v in {**ev[key], **body[key]}.items() if v is not None}
                if ("date" in merged[key]) == ("dateTime" in merged[key]):
                    return _Exec(ValueError(f"Invalid {key} time."))
        ev.update(merged)
        return _Exec(ev)

    def delete(self, calendarId, eventId):
        self.calls.append(("delete", eventId))
        self.events_store.pop(eventId, None)
        return _Exec({})


class FakeLLM:
    """Returns queued responses; records prompts."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, messages, json_schema=None, max_tokens=None):
        self.prompts.append(messages)
        r = self.replies.pop(0) if self.replies else {"relevant": False, "summary": "", "obligations": []}
        return r if isinstance(r, str) else json.dumps(r)

    def chat_json(self, messages, schema, max_tokens=None):
        from familyagent.llm import extract_json

        return extract_json(self.chat(messages, schema, max_tokens))

    def close(self):
        pass


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, target, text):
        self.sent.append((target, text))

    def status(self):
        return {"connected": True}

    def list_chats(self):
        return [{"id": "123@g.us", "name": "Family", "group": True}]


def ob(title, start, **kw):
    base = {"action": "create", "existing_id": None, "title": title, "kind": "event", "start": start, "end": None,
            "all_day": False, "location": None, "child": None, "organization": None, "notes": "",
            "action_required": None, "confidence": 0.9}
    base.update(kw)
    return base
