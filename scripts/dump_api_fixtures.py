"""Regenerate the JSON fixtures the Swift FamilyAgentKit tests decode.

    python scripts/dump_api_fixtures.py

Runs the real API against a throwaway database with fake Google/WhatsApp services,
so the fixtures always match what the engine actually returns.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "macos/FamilyAgent/Tests/FamilyAgentKitTests/Fixtures"
sys.path.insert(0, str(ROOT))
os.environ["FAMILYAGENT_HOME"] = tempfile.mkdtemp()
os.environ["FAMILYAGENT_SECRET_BACKEND"] = "file"

from fastapi.testclient import TestClient  # noqa: E402

from familyagent.db import Database  # noqa: E402
from familyagent.engine import Engine  # noqa: E402
from familyagent.google_auth import RECONNECT_MESSAGE  # noqa: E402
from familyagent.web.api import create_app  # noqa: E402
from tests.conftest import FakeCalendar, FakeLLM, FakeSender  # noqa: E402


class QRSender(FakeSender):
    def status(self):
        return {"ok": True, "connected": False, "state": "waiting_for_scan", "me": None,
                "qr": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="}


def main():
    db = Database()
    cal = FakeCalendar()
    eng = Engine(db, gmail_factory=lambda e: None, calendar_factory=lambda e: cal,
                 llm_factory=lambda s: FakeLLM([]), whatsapp_factory=lambda s: QRSender())
    c = TestClient(create_app(eng, token="t"), headers={"Authorization": "Bearer t"})
    s = db.get_settings()
    s.calendar.account_email, s.calendar.calendar_id, s.children = "parent@example.com", "fam", ["Ava", "Leo"]
    db.save_settings(s)
    db.add_account("parent@example.com")
    c.post("/api/obligations", json={"title": "Soccer practice", "start_date": "2099-03-10", "start_time": "17:00", "child": "Ava", "location": "Field 3"})
    c.post("/api/obligations", json={"title": "Permission slip", "kind": "deadline", "start_date": "2099-03-11", "status": "proposed", "action_required": "Return signed slip"})
    c.post("/api/actions/digest")
    run = db.start_run("scan"); db.finish_run(run, "ok", {"messages": 3})
    db.execute("INSERT INTO processed_messages VALUES (1, 'm1', '2099-03-01T12:00:00+00:00', 1, 'Practice', 'Soccer update', NULL)")

    # Scan progress: one snapshot mid-scan (model reading the 2nd of 3 emails), one finished.
    p = eng.progress
    p.begin(run_id=run, account_count=1)
    p.account("parent@example.com", 1)
    p.found(3)
    p.email_step("fetching")
    p.email_step("reading", "Practice moved to Tuesday")
    p.email_step("saving")
    p.email_done("Practice moved to Tuesday", True, {"created": 1}, None)
    p.email_step("fetching")
    p.email_step("reading", "Permission slip due Friday")
    progress_running = c.get("/api/progress")
    p.email_done("Permission slip due Friday", True, {"created": 1, "updated": 1}, None)
    p.email_step("fetching")
    p.email_done(None, False, {}, "Gmail said: message not found")
    p.calendar()
    p.calendar_done({"created": 2, "updated": 1, "deleted": 0, "errors": 0})
    p.end(True)

    fixtures = {
        "progress": progress_running,
        "progress_finished": c.get("/api/progress"),
        "status": c.get("/api/status"),
        "obligations": c.get("/api/obligations?status=all"),
        "obligation_result": c.post("/api/obligations/1/approve"),
        "accounts": c.get("/api/accounts"),
        "settings": c.get("/api/settings"),
        "secrets": c.get("/api/secrets"),
        "cron_next": c.get("/api/cron/next", params={"cron": "0 7 * * *"}),
        "whatsapp_status": c.get("/api/whatsapp/status"),
        "whatsapp_chats": c.get("/api/whatsapp/chats"),
        "digests": c.get("/api/digests"),
        "runs": c.get("/api/runs"),
        "messages": c.get("/api/messages"),
        "calendars": c.get("/api/calendars"),
    }
    p.begin(run_id=run + 1, account_count=1)
    p.account("parent@example.com", 1)
    p.account_failed("parent@example.com", RECONNECT_MESSAGE)
    p.calendar()
    p.calendar_done({"skipped": "Reconnect the Google account in Gmail Accounts."})
    p.end(False)
    fixtures["progress_auth_failed"] = c.get("/api/progress")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, resp in fixtures.items():
        assert resp.status_code == 200, (name, resp.text)
        (OUT / f"{name}.json").write_text(json.dumps(resp.json(), indent=2, sort_keys=True) + "\n")
    print(f"wrote {len(fixtures)} fixtures to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
