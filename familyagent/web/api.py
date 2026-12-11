"""Local JSON API for the native macOS app (bound to 127.0.0.1).

Every /api route requires `Authorization: Bearer <token>`, where the token is the
contents of `<data dir>/api_token` (created on first start, mode 0600). The only
browser-facing route is the Google OAuth redirect target, /oauth/callback.
"""
from __future__ import annotations

import html
import logging
import os
import secrets
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, available_timezones

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ValidationError
from starlette.middleware.base import BaseHTTPMiddleware

from .. import __version__, calendar_sync, google_auth
from ..config import Settings, data_dir
from ..engine import Engine
from ..extractor import fingerprint, normalize_when
from ..llm import LLMClient
from ..scheduler import Scheduler, next_runs, validate_cron
from ..secrets import get_secret, set_secret

log = logging.getLogger(__name__)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}
SECRET_NAMES = {"whatsapp_bridge_token", "whatsapp_cloud_token", "llm_api_key"}
STATUS_FILTERS = {"upcoming", "past", "proposed", "approved", "rejected", "cancelled", "all"}


def api_token() -> str:
    """Shared secret between this server and the Mac app."""
    p = data_dir() / "api_token"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(32))
        os.chmod(p, 0o600)
    return p.read_text().strip()


class LocalOnly(BaseHTTPMiddleware):
    """Reject DNS rebinding (Host header) and any browser-originated API call (Origin header)."""

    async def dispatch(self, request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in LOCAL_HOSTS:
            return PlainTextResponse("Forbidden host", status_code=403)
        if request.headers.get("origin") and request.url.path.startswith("/api"):
            return PlainTextResponse("Browser requests not allowed", status_code=403)
        return await call_next(request)


# ---------------------------------------------------------------- payloads
class ObligationIn(BaseModel):
    title: str
    kind: Literal["event", "deadline", "task"] = "event"
    start_date: str  # YYYY-MM-DD
    start_time: str | None = None  # HH:MM; None = all day
    end_date: str | None = None
    end_time: str | None = None
    location: str | None = None
    child: str | None = None
    organization: str | None = None
    notes: str = ""
    action_required: str | None = None
    status: Literal["approved", "proposed", "cancelled", "rejected"] = "approved"


class AccountPatch(BaseModel):
    label: str | None = None
    query: str | None = None
    lookback_days: int | None = None
    scan_enabled: bool | None = None


class SecretIn(BaseModel):
    name: str
    value: str


def ob_json(row) -> dict[str, Any]:
    d = dict(row)
    d["all_day"] = bool(d["all_day"])
    d["needs_sync"] = bool(d["needs_sync"])
    d["on_calendar"] = bool(d.get("calendar_event_id"))
    return d


def account_json(row) -> dict[str, Any]:
    return {**dict(row), "scan_enabled": bool(row["scan_enabled"])}


def create_app(engine: Engine, scheduler: Scheduler | None = None, token: str | None = None) -> FastAPI:
    app = FastAPI(title="Family Agent", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnly)
    db = engine.db
    expected = f"Bearer {token or api_token()}"

    def auth(request: Request) -> None:
        if not secrets.compare_digest(request.headers.get("authorization", ""), expected):
            raise HTTPException(401, "Missing or wrong API token")

    api = [Depends(auth)]

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return JSONResponse({"error": detail}, status_code=exc.status_code)

    def tz_today(s: Settings) -> str:
        return datetime.now(ZoneInfo(s.timezone)).date().isoformat()

    def iso(dt: datetime | None) -> str | None:
        return dt.isoformat() if dt else None

    def sync_quietly() -> str | None:
        try:
            engine.sync_calendar()
            return None
        except Exception as e:
            log.warning("calendar sync failed: %s", e)
            return str(e)

    # ------------------------------------------------------------- status
    @app.get("/api/status", dependencies=api)
    def status():
        s = engine.settings
        problems = []
        if not google_auth.has_client_config():
            problems.append({"text": "Add your Google OAuth client", "section": "accounts"})
        if not db.accounts():
            problems.append({"text": "Connect a Gmail account", "section": "accounts"})
        if not s.calendar.calendar_id:
            problems.append({"text": "Choose the calendar to post to", "section": "calendar"})
        if s.whatsapp.enabled and not s.whatsapp.target:
            problems.append({"text": "Pick the WhatsApp chat for digests", "section": "whatsapp"})
        last_scan = db.one("SELECT * FROM runs WHERE kind='scan' ORDER BY id DESC LIMIT 1")
        return {
            "version": __version__,
            "review_count": db.one("SELECT COUNT(*) n FROM obligations WHERE status='proposed'")["n"],
            "upcoming_count": db.one(
                "SELECT COUNT(*) n FROM obligations WHERE status IN ('approved','proposed') AND substr(start,1,10) >= ?",
                (tz_today(s),),
            )["n"],
            "sync_error_count": db.one("SELECT COUNT(*) n FROM obligations WHERE sync_error IS NOT NULL")["n"],
            "next_scan": iso(scheduler.next_run("scan")) if scheduler else None,
            "next_digest": iso(scheduler.next_run("digest")) if scheduler else None,
            "last_scan": dict(last_scan) if last_scan else None,
            "problems": problems,
        }

    # -------------------------------------------------------- obligations
    @app.get("/api/obligations", dependencies=api)
    def list_obligations(status: str = "upcoming"):
        if status not in STATUS_FILTERS:
            raise HTTPException(400, f"status must be one of {sorted(STATUS_FILTERS)}")
        today = tz_today(engine.settings)
        if status == "upcoming":
            rows = db.query(
                "SELECT * FROM obligations WHERE status IN ('approved','proposed') AND substr(start,1,10) >= ? ORDER BY start",
                (today,),
            )
        elif status == "past":
            rows = db.query("SELECT * FROM obligations WHERE substr(start,1,10) < ? ORDER BY start DESC LIMIT 300", (today,))
        elif status == "all":
            rows = db.query("SELECT * FROM obligations ORDER BY start DESC LIMIT 1000")
        else:
            rows = db.query("SELECT * FROM obligations WHERE status = ? ORDER BY start LIMIT 500", (status,))
        return [ob_json(r) for r in rows]

    def fields_from(body: ObligationIn) -> dict[str, Any]:
        tz = ZoneInfo(engine.settings.timezone)
        all_day = not body.start_time
        start, all_day = normalize_when(
            f"{body.start_date}T{body.start_time}" if body.start_time else body.start_date, all_day, tz
        )
        if start is None:
            raise HTTPException(422, "Invalid start date/time")
        end = None
        if body.end_date or body.end_time:
            end_date = body.end_date or body.start_date
            end, _ = normalize_when(f"{end_date}T{body.end_time}" if body.end_time and not all_day else end_date, all_day, tz)
            if end is not None and end < start:
                raise HTTPException(422, "End is before start")
        if not body.title.strip():
            raise HTTPException(422, "Title is required")
        return {
            "title": body.title.strip(), "kind": body.kind, "start": start, "end": end, "all_day": int(all_day),
            "location": body.location or None, "child": body.child or None, "organization": body.organization or None,
            "notes": body.notes, "action_required": body.action_required or None, "status": body.status,
            "needs_sync": 1, "fingerprint": fingerprint(body.title, start, body.child or None),
        }

    def with_warning(ob_id: int, warning: str | None) -> dict:
        return {"obligation": ob_json(db.obligation(ob_id)), "sync_warning": warning}

    @app.post("/api/obligations", dependencies=api)
    def create_obligation(body: ObligationIn):
        ob_id = db.insert_obligation({**fields_from(body), "confidence": 1.0, "source_subject": "Added manually"})
        return with_warning(ob_id, sync_quietly())

    @app.get("/api/obligations/{ob_id}", dependencies=api)
    def get_obligation(ob_id: int):
        row = db.obligation(ob_id)
        if not row:
            raise HTTPException(404, "Not found")
        return ob_json(row)

    @app.put("/api/obligations/{ob_id}", dependencies=api)
    def update_obligation(ob_id: int, body: ObligationIn):
        if not db.obligation(ob_id):
            raise HTTPException(404, "Not found")
        db.update_obligation(ob_id, fields_from(body))
        return with_warning(ob_id, sync_quietly())

    def set_status(ob_id: int, status: str) -> dict:
        if not db.obligation(ob_id):
            raise HTTPException(404, "Not found")
        db.update_obligation(ob_id, {"status": status, "needs_sync": 1})
        return with_warning(ob_id, sync_quietly())

    @app.post("/api/obligations/approve-all", dependencies=api)
    def approve_all():
        n = db.execute("UPDATE obligations SET status='approved', needs_sync=1 WHERE status='proposed'")
        return {"approved": n, "sync_warning": sync_quietly()}

    @app.post("/api/obligations/{ob_id}/approve", dependencies=api)
    def approve(ob_id: int):
        return set_status(ob_id, "approved")

    @app.post("/api/obligations/{ob_id}/reject", dependencies=api)
    def reject(ob_id: int):
        return set_status(ob_id, "rejected")

    # ----------------------------------------------------------- actions
    @app.post("/api/actions/scan", dependencies=api)
    def action_scan():
        if scheduler:
            scheduler.run_scan_now()
            return {"started": True}
        engine.scan_all()
        return {"started": True}

    @app.get("/api/progress", dependencies=api)
    def progress():
        """Live state of the current (or last) mail scan; the app polls this every few seconds."""
        return engine.progress.snapshot()

    @app.post("/api/actions/sync", dependencies=api)
    def action_sync():
        try:
            return engine.sync_calendar()
        except Exception as e:
            raise HTTPException(502, f"Calendar sync failed: {e}")

    @app.post("/api/actions/digest", dependencies=api)
    def action_digest():
        return engine.send_digest(force=True)

    @app.get("/api/digest/preview", dependencies=api)
    def digest_preview():
        return {"text": engine.preview_digest()}

    @app.get("/api/digests", dependencies=api)
    def digests():
        return [dict(r) for r in db.query("SELECT * FROM digests ORDER BY id DESC LIMIT 30")]

    # ---------------------------------------------------------- accounts
    @app.get("/api/accounts", dependencies=api)
    def accounts():
        return {"has_oauth_client": google_auth.has_client_config(), "accounts": [account_json(a) for a in db.accounts()]}

    @app.put("/api/google/client", dependencies=api)
    async def upload_client(request: Request):
        try:
            google_auth.save_client_config(await request.body())
        except Exception as e:
            raise HTTPException(422, f"Not a usable Google OAuth client file: {e}")
        return {"ok": True}

    @app.post("/api/google/auth-url", dependencies=api)
    def auth_url(request: Request, login_hint: str | None = Body(None, embed=True)):
        port = request.url.port or engine.settings.ui_port
        try:
            return {"url": google_auth.start_flow(f"http://127.0.0.1:{port}/oauth/callback", login_hint)}
        except google_auth.NotConfigured as e:
            raise HTTPException(409, str(e))

    @app.get("/oauth/callback", response_class=HTMLResponse)
    def oauth_callback(request: Request, state: str = "", error: str = ""):
        def page(title: str, body: str) -> HTMLResponse:
            return HTMLResponse(
                "<!doctype html><meta charset=utf-8><title>Family Agent</title>"
                "<body style='font:16px -apple-system,sans-serif;text-align:center;margin-top:20vh'>"
                f"<h2>{html.escape(title)}</h2><p>{html.escape(body)}</p></body>"
            )

        if error:
            return page("Not connected", f"Google said: {error}. You can close this tab.")
        try:
            email = google_auth.finish_flow(state, str(request.url).replace("localhost", "127.0.0.1"))
        except Exception as e:
            log.exception("oauth callback failed")
            return page("Not connected", f"{e}. Close this tab and try again from Family Agent.")
        db.add_account(email)
        s = engine.settings
        if not s.calendar.account_email:
            s.calendar.account_email = email
            db.save_settings(s)
        return page(f"Connected {email}", "You can close this tab and return to Family Agent.")

    @app.patch("/api/accounts/{acct_id}", dependencies=api)
    def patch_account(acct_id: int, body: AccountPatch):
        acct = db.account(acct_id)
        if not acct:
            raise HTTPException(404, "Not found")
        db.execute(
            "UPDATE accounts SET label=?, query=?, lookback_days=?, scan_enabled=? WHERE id=?",
            (
                body.label if body.label is not None else acct["label"],
                body.query if body.query is not None else acct["query"],
                max(1, min(365, body.lookback_days)) if body.lookback_days is not None else acct["lookback_days"],
                int(body.scan_enabled) if body.scan_enabled is not None else acct["scan_enabled"],
                acct_id,
            ),
        )
        return account_json(db.account(acct_id))

    @app.post("/api/accounts/{acct_id}/rescan", dependencies=api)
    def rescan_account(acct_id: int):
        db.execute("DELETE FROM processed_messages WHERE account_id=?", (acct_id,))
        db.execute("UPDATE accounts SET last_scan_at=NULL WHERE id=?", (acct_id,))
        return {"ok": True}

    @app.delete("/api/accounts/{acct_id}", dependencies=api)
    def delete_account(acct_id: int):
        acct = db.account(acct_id)
        if acct:
            google_auth.forget(acct["email"])
            db.execute("DELETE FROM accounts WHERE id=?", (acct_id,))
        return {"ok": True}

    # ---------------------------------------------------------- calendar
    @app.get("/api/calendars", dependencies=api)
    def calendars(account_email: str | None = None):
        email = account_email or engine.settings.calendar.account_email
        if not email:
            return []
        try:
            return calendar_sync.list_calendars(engine.calendar_factory(email))
        except Exception as e:
            raise HTTPException(502, f"Could not list calendars: {e}")

    # ---------------------------------------------------------- settings
    @app.get("/api/settings", dependencies=api)
    def get_settings():
        return engine.settings.model_dump()

    @app.put("/api/settings", dependencies=api)
    def put_settings(body: dict = Body(...)):
        try:
            s = Settings.model_validate(body)
        except ValidationError as e:
            raise HTTPException(422, "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()))
        if s.timezone not in available_timezones():
            raise HTTPException(422, f"Unknown timezone {s.timezone}")
        try:
            validate_cron(s.whatsapp.cron, s.timezone)
        except ValueError as e:
            raise HTTPException(422, str(e))
        s.scan_interval_minutes = max(1, min(1440, s.scan_interval_minutes))
        s.max_messages_per_scan = max(1, min(500, s.max_messages_per_scan))
        s.whatsapp.horizon_days = max(1, min(60, s.whatsapp.horizon_days))
        s.calendar.auto_confidence_threshold = max(0.0, min(1.0, s.calendar.auto_confidence_threshold))
        s.calendar.reminder_minutes = [m for m in s.calendar.reminder_minutes if 0 <= m <= 40320][:5]
        db.save_settings(s)
        if scheduler:
            scheduler.apply_settings()
        return s.model_dump()

    @app.get("/api/secrets", dependencies=api)
    def which_secrets():
        return {name: bool(get_secret(name)) for name in sorted(SECRET_NAMES)}

    @app.put("/api/secrets", dependencies=api)
    def put_secret(body: SecretIn):
        if body.name not in SECRET_NAMES:
            raise HTTPException(400, "Unknown secret")
        set_secret(body.name, body.value.strip())
        return {"ok": True}

    @app.get("/api/timezones", dependencies=api)
    def timezones():
        return sorted(available_timezones())

    @app.get("/api/cron/next", dependencies=api)
    def cron_next(cron: str, n: int = 3):
        try:
            runs = next_runs(cron, engine.settings.timezone, max(1, min(n, 10)))
            return {"valid": True, "error": None, "next": [d.isoformat() for d in runs]}
        except ValueError as e:
            return {"valid": False, "error": str(e), "next": []}

    @app.post("/api/llm/test", dependencies=api)
    def test_llm():
        llm = LLMClient(engine.settings.llm)
        t0 = datetime.now()
        try:
            reply = llm.chat_json(
                [{"role": "user", "content": 'Reply with JSON {"ok": true, "model": "<your name>"}'}],
                {"type": "object", "properties": {"ok": {"type": "boolean"}, "model": {"type": "string"}},
                 "required": ["ok", "model"], "additionalProperties": False},
                max_tokens=200,
            )
            return {"ok": True, "seconds": round((datetime.now() - t0).total_seconds(), 2), "reply": str(reply), "error": None}
        except Exception as e:
            return {"ok": False, "seconds": round((datetime.now() - t0).total_seconds(), 2), "reply": None, "error": str(e)}
        finally:
            llm.close()

    # ---------------------------------------------------------- whatsapp
    @app.get("/api/whatsapp/status", dependencies=api)
    def wa_status():
        try:
            st = engine.whatsapp_factory(engine.settings).status()
            return {"reachable": True, "connected": bool(st.get("connected")), "state": st.get("state"),
                    "me": st.get("me"), "qr": st.get("qr"), "error": None}
        except Exception as e:
            return {"reachable": False, "connected": False, "state": None, "me": None, "qr": None, "error": str(e)}

    @app.get("/api/whatsapp/chats", dependencies=api)
    def wa_chats():
        try:
            return engine.whatsapp_factory(engine.settings).list_chats()
        except Exception as e:
            raise HTTPException(502, str(e))

    # ---------------------------------------------------------- activity
    @app.get("/api/runs", dependencies=api)
    def runs(limit: int = 50):
        return [dict(r) for r in db.query("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),))]

    @app.get("/api/messages", dependencies=api)
    def messages(limit: int = 150):
        rows = db.query(
            "SELECT p.*, a.email FROM processed_messages p JOIN accounts a ON a.id=p.account_id "
            "ORDER BY processed_at DESC LIMIT ?",
            (max(1, min(limit, 1000)),),
        )
        return [{**dict(r), "relevant": bool(r["relevant"])} for r in rows]

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    return app
