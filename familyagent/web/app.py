"""Local web UI (bound to 127.0.0.1). Server-rendered pages with plain HTML forms."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo, available_timezones

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from .. import calendar_sync, google_auth
from ..config import Settings
from ..engine import Engine
from ..extractor import fingerprint, normalize_when
from ..llm import LLMClient
from ..scheduler import DOW, PRESETS, Scheduler, cadence_to_cron, cron_to_cadence, next_runs, validate_cron
from ..secrets import get_secret, set_secret
from ..whatsapp import make_sender

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}


class LocalOnly(BaseHTTPMiddleware):
    """Block DNS-rebinding (Host check) and cross-site form posts (Origin check)."""

    async def dispatch(self, request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in LOCAL_HOSTS:
            return PlainTextResponse("Forbidden host", status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin and origin != "null" and urlparse(origin).hostname not in LOCAL_HOSTS:
                return PlainTextResponse("Cross-site request blocked", status_code=403)
        return await call_next(request)


def redirect(path: str, msg: str | None = None, error: bool = False) -> RedirectResponse:
    if msg:
        sep = "&" if "?" in path else "?"
        path = f"{path}{sep}{'err' if error else 'msg'}={quote(msg)}"
    return RedirectResponse(path, status_code=303)


def create_app(engine: Engine, scheduler: Scheduler | None = None) -> FastAPI:
    app = FastAPI(title="Family Agent", docs_url=None, redoc_url=None)
    app.add_middleware(LocalOnly)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    db = engine.db

    def tz_now(s: Settings) -> datetime:
        return datetime.now(ZoneInfo(s.timezone))

    def fmt_when(ob) -> str:
        d = date.fromisoformat(ob["start"][:10])
        s = d.strftime("%a %b %-d")
        if not ob["all_day"]:
            s += datetime.fromisoformat(ob["start"]).strftime(" · %-I:%M %p")
        if ob["end"] and ob["end"][:10] != ob["start"][:10]:
            s += " → " + date.fromisoformat(ob["end"][:10]).strftime("%a %b %-d")
        return s

    templates.env.globals["fmt_when"] = fmt_when
    templates.env.filters["localtime"] = lambda iso, tz="UTC": (
        datetime.fromisoformat(iso).astimezone(ZoneInfo(tz)).strftime("%b %-d %-I:%M %p") if iso else "—"
    )

    def render(request: Request, name: str, **ctx) -> HTMLResponse:
        s = engine.settings
        ctx.setdefault("settings", s)
        ctx["msg"] = request.query_params.get("msg")
        ctx["err"] = request.query_params.get("err")
        ctx["nav"] = name.split(".")[0]
        ctx["review_count"] = db.one("SELECT COUNT(*) n FROM obligations WHERE status='proposed'")["n"]
        return templates.TemplateResponse(request, name, ctx)

    def reschedule():
        if scheduler:
            scheduler.apply_settings()

    # ---------------------------------------------------------------- dashboard
    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        s = engine.settings
        today = tz_now(s).date().isoformat()
        upcoming = db.query(
            "SELECT * FROM obligations WHERE status IN ('approved','proposed') AND substr(start,1,10) >= ? ORDER BY start LIMIT 40",
            (today,),
        )
        review = db.query("SELECT * FROM obligations WHERE status='proposed' ORDER BY start LIMIT 50")
        runs = db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 8")
        problems = []
        if not google_auth.has_client_config():
            problems.append(("Google OAuth client not uploaded", "/accounts"))
        if not db.accounts():
            problems.append(("No Gmail accounts connected", "/accounts"))
        if not s.calendar.calendar_id:
            problems.append(("No target calendar chosen", "/calendar"))
        if s.whatsapp.enabled and not s.whatsapp.target:
            problems.append(("WhatsApp digest enabled but no chat selected", "/whatsapp"))
        return render(
            request, "dashboard.html", upcoming=upcoming, review=review, runs=runs, problems=problems,
            next_scan=scheduler.next_run("scan") if scheduler else None,
            next_digest=scheduler.next_run("digest") if scheduler else None,
            sync_errors=db.query("SELECT id, title, sync_error FROM obligations WHERE sync_error IS NOT NULL LIMIT 10"),
        )

    @app.post("/actions/scan")
    def action_scan():
        if scheduler:
            scheduler.run_scan_now()
            return redirect("/", "Scan started – refresh in a minute.")
        return redirect("/", f"Scan result: {engine.scan_all()}")

    @app.post("/actions/sync")
    def action_sync():
        try:
            return redirect("/", f"Calendar sync: {engine.sync_calendar()}")
        except Exception as e:
            return redirect("/", f"Calendar sync failed: {e}", error=True)

    @app.post("/actions/digest")
    def action_digest():
        res = engine.send_digest(force=True)
        if res.get("sent"):
            return redirect("/whatsapp", "Digest sent.")
        return redirect("/whatsapp", f"Digest not sent: {res.get('error') or res.get('skipped')}", error=True)

    # -------------------------------------------------------------- obligations
    @app.get("/obligations", response_class=HTMLResponse)
    def obligations(request: Request, status: str = "upcoming"):
        s = engine.settings
        today = tz_now(s).date().isoformat()
        if status == "upcoming":
            rows = db.query("SELECT * FROM obligations WHERE status IN ('approved','proposed') AND substr(start,1,10) >= ? ORDER BY start", (today,))
        elif status == "past":
            rows = db.query("SELECT * FROM obligations WHERE substr(start,1,10) < ? ORDER BY start DESC LIMIT 200", (today,))
        else:
            rows = db.query("SELECT * FROM obligations WHERE status = ? ORDER BY start DESC LIMIT 300", (status,))
        return render(request, "obligations.html", rows=rows, status=status)

    def _safe_back(back: str) -> str:
        return back if back.startswith("/") and not back.startswith("//") else "/"

    def _set_status(ob_id: int, status: str):
        db.update_obligation(ob_id, {"status": status, "needs_sync": 1})
        try:
            engine.sync_calendar()
        except Exception as e:
            log.warning("sync after status change failed: %s", e)

    @app.post("/obligations/{ob_id}/approve")
    def approve(ob_id: int, back: str = Form("/")):
        _set_status(ob_id, "approved")
        return redirect(_safe_back(back), "Approved and sent to calendar.")

    @app.post("/obligations/{ob_id}/reject")
    def reject(ob_id: int, back: str = Form("/")):
        _set_status(ob_id, "rejected")
        return redirect(_safe_back(back), "Dismissed.")

    @app.post("/obligations/approve-all")
    def approve_all():
        db.execute("UPDATE obligations SET status='approved', needs_sync=1 WHERE status='proposed'")
        try:
            engine.sync_calendar()
        except Exception as e:
            return redirect("/", f"Approved, but calendar sync failed: {e}", error=True)
        return redirect("/", "All approved.")

    @app.get("/obligations/{ob_id}", response_class=HTMLResponse)
    def edit_obligation(request: Request, ob_id: int):
        ob = db.obligation(ob_id)
        if not ob:
            return redirect("/obligations", "Not found", error=True)
        return render(request, "obligation_edit.html", ob=ob)

    @app.get("/obligations-new", response_class=HTMLResponse)
    def new_obligation(request: Request):
        return render(request, "obligation_edit.html", ob=None)

    @app.post("/obligations/save")
    def save_obligation(
        ob_id: str = Form(""), title: str = Form(...), kind: str = Form("event"), start_date: str = Form(...),
        start_time: str = Form(""), end_date: str = Form(""), end_time: str = Form(""), location: str = Form(""),
        child: str = Form(""), organization: str = Form(""), notes: str = Form(""), action_required: str = Form(""),
        status: str = Form("approved"),
    ):
        s = engine.settings
        tz = ZoneInfo(s.timezone)
        all_day = not start_time
        start, all_day = normalize_when(f"{start_date}T{start_time}" if start_time else start_date, all_day, tz)
        end = None
        if end_date or end_time:
            end, _ = normalize_when(
                f"{end_date or start_date}T{end_time}" if (end_time and not all_day) else (end_date or start_date), all_day, tz
            )
        if start is None:
            return redirect("/obligations-new", "Invalid start date", error=True)
        fields = {
            "title": title.strip(), "kind": kind, "start": start, "end": end, "all_day": int(all_day),
            "location": location or None, "child": child or None, "organization": organization or None,
            "notes": notes, "action_required": action_required or None, "status": status, "needs_sync": 1,
            "fingerprint": fingerprint(title, start, child or None),
        }
        if ob_id:
            db.update_obligation(int(ob_id), fields)
        else:
            db.insert_obligation({**fields, "confidence": 1.0, "source_subject": "Added manually"})
        try:
            engine.sync_calendar()
        except Exception as e:
            return redirect("/obligations", f"Saved, but calendar sync failed: {e}", error=True)
        return redirect("/obligations", "Saved.")

    # ----------------------------------------------------------------- accounts
    def redirect_uri(request: Request) -> str:
        port = request.url.port or engine.settings.ui_port
        return f"http://127.0.0.1:{port}/oauth/callback"

    @app.get("/accounts", response_class=HTMLResponse)
    def accounts(request: Request):
        return render(
            request, "accounts.html", accounts=db.accounts(), has_client=google_auth.has_client_config(),
            redirect_uri=redirect_uri(request),
        )

    @app.post("/accounts/client")
    async def upload_client(file: UploadFile = File(...)):
        try:
            google_auth.save_client_config(await file.read())
        except Exception as e:
            return redirect("/accounts", f"Could not use that file: {e}", error=True)
        return redirect("/accounts", "OAuth client saved. Now connect an account.")

    @app.get("/oauth/start")
    def oauth_start(request: Request, hint: str = ""):
        try:
            return RedirectResponse(google_auth.start_flow(redirect_uri(request), hint or None))
        except Exception as e:
            return redirect("/accounts", str(e), error=True)

    @app.get("/oauth/callback")
    def oauth_callback(request: Request, state: str = "", error: str = ""):
        if error:
            return redirect("/accounts", f"Google said: {error}", error=True)
        try:
            email = google_auth.finish_flow(state, str(request.url).replace("localhost", "127.0.0.1"))
        except Exception as e:
            log.exception("oauth callback failed")
            return redirect("/accounts", f"Connecting failed: {e}", error=True)
        db.add_account(email)
        s = engine.settings
        if not s.calendar.account_email:
            s.calendar.account_email = email
            db.save_settings(s)
        return redirect("/accounts", f"Connected {email}.")

    @app.post("/accounts/{acct_id}")
    def update_account(
        acct_id: int, label: str = Form(""), query: str = Form(""), lookback_days: int = Form(14),
        scan_enabled: str = Form(""),
    ):
        db.execute(
            "UPDATE accounts SET label=?, query=?, lookback_days=?, scan_enabled=? WHERE id=?",
            (label, query, max(1, min(365, lookback_days)), int(bool(scan_enabled)), acct_id),
        )
        return redirect("/accounts", "Account updated.")

    @app.post("/accounts/{acct_id}/rescan")
    def rescan_account(acct_id: int):
        db.execute("DELETE FROM processed_messages WHERE account_id=?", (acct_id,))
        db.execute("UPDATE accounts SET last_scan_at=NULL WHERE id=?", (acct_id,))
        return redirect("/accounts", "History cleared; the next scan re-reads the lookback window.")

    @app.post("/accounts/{acct_id}/delete")
    def delete_account(acct_id: int):
        acct = db.account(acct_id)
        if acct:
            google_auth.forget(acct["email"])
            db.execute("DELETE FROM accounts WHERE id=?", (acct_id,))
        return redirect("/accounts", "Account disconnected.")

    # ----------------------------------------------------------------- calendar
    @app.get("/calendar", response_class=HTMLResponse)
    def calendar_page(request: Request):
        s = engine.settings
        calendars, cal_error = [], None
        if s.calendar.account_email:
            try:
                calendars = calendar_sync.list_calendars(engine.calendar_factory(s.calendar.account_email))
            except Exception as e:
                cal_error = str(e)
        return render(request, "calendar.html", accounts=db.accounts(), calendars=calendars, cal_error=cal_error)

    @app.post("/calendar")
    def save_calendar(
        account_email: str = Form(""), calendar_id: str = Form(""), mode: str = Form("auto"),
        threshold: float = Form(0.75), delete_on_cancel: str = Form(""), reminders: str = Form("1440,60"),
        prefix_child_name: str = Form(""),
    ):
        s = engine.settings
        if account_email != s.calendar.account_email:
            calendar_id = ""  # calendars differ per account
        s.calendar.account_email = account_email
        s.calendar.calendar_id = calendar_id
        s.calendar.mode = "review" if mode == "review" else "auto"
        s.calendar.auto_confidence_threshold = max(0.0, min(1.0, threshold))
        s.calendar.delete_on_cancel = bool(delete_on_cancel)
        s.calendar.prefix_child_name = bool(prefix_child_name)
        try:
            s.calendar.reminder_minutes = [int(x) for x in reminders.replace(" ", "").split(",") if x][:5]
        except ValueError:
            return redirect("/calendar", "Reminders must be minutes, comma separated", error=True)
        db.save_settings(s)
        return redirect("/calendar", "Calendar settings saved.")

    # ----------------------------------------------------------------- whatsapp
    @app.get("/whatsapp", response_class=HTMLResponse)
    def whatsapp_page(request: Request):
        s = engine.settings
        status, chats, wa_error = {}, [], None
        try:
            sender = make_sender(s.whatsapp)
            status = sender.status()
            if status.get("connected"):
                chats = sender.list_chats()
        except Exception as e:
            wa_error = str(e)
        try:
            upcoming = next_runs(s.whatsapp.cron, s.timezone, 3)
        except ValueError:
            upcoming = []
        return render(
            request, "whatsapp.html", wa_status=status, chats=chats, wa_error=wa_error, presets=PRESETS, dow=DOW,
            upcoming_runs=upcoming, cadence=cron_to_cadence(s.whatsapp.cron), preview=engine.preview_digest(),
            has_bridge_token=bool(get_secret("whatsapp_bridge_token")), has_cloud_token=bool(get_secret("whatsapp_cloud_token")),
            history=db.query("SELECT * FROM digests ORDER BY id DESC LIMIT 10"),
        )

    @app.post("/whatsapp")
    def save_whatsapp(
        enabled: str = Form(""), provider: str = Form("bridge"), bridge_url: str = Form("http://127.0.0.1:3077"),
        target: str = Form(""), target_name: str = Form(""), cloud_phone_number_id: str = Form(""),
        preset: str = Form("daily"), time: str = Form("07:00"), weekday: str = Form("sun"), second_time: str = Form("17:00"),
        cron: str = Form(""), horizon_days: int = Form(7), use_llm_summary: str = Form(""), skip_if_empty: str = Form(""),
        bridge_token: str = Form(""), cloud_token: str = Form(""),
    ):
        s = engine.settings
        w = s.whatsapp
        try:
            w.cron = cadence_to_cron(preset, time, weekday, second_time, cron)
            validate_cron(w.cron, s.timezone)
        except ValueError as e:
            return redirect("/whatsapp", str(e), error=True)
        w.enabled = bool(enabled)
        w.provider = "cloud_api" if provider == "cloud_api" else "bridge"
        w.bridge_url = bridge_url.strip()
        if target:
            # target may come as "jid|name" from the chat picker
            jid, _, name = target.partition("|")
            w.target, w.target_name = jid.strip(), (name or target_name).strip()
        w.cloud_phone_number_id = cloud_phone_number_id.strip()
        w.horizon_days = max(1, min(60, horizon_days))
        w.use_llm_summary = bool(use_llm_summary)
        w.skip_if_empty = bool(skip_if_empty)
        if bridge_token:
            set_secret("whatsapp_bridge_token", bridge_token.strip())
        if cloud_token:
            set_secret("whatsapp_cloud_token", cloud_token.strip())
        db.save_settings(s)
        reschedule()
        return redirect("/whatsapp", "WhatsApp settings saved.")

    @app.get("/whatsapp/qr")
    def whatsapp_qr():
        try:
            return JSONResponse(make_sender(engine.settings.whatsapp).status())
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=502)

    # ----------------------------------------------------------------- settings
    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        return render(request, "settings.html", timezones=sorted(available_timezones()), has_llm_key=bool(get_secret("llm_api_key")))

    @app.post("/settings")
    def save_settings(
        timezone: str = Form(...), family_context: str = Form(""), children: str = Form(""),
        scan_interval_minutes: int = Form(15), max_messages_per_scan: int = Form(75),
        base_url: str = Form(...), model: str = Form(...), reasoning_effort: str = Form("low"),
        temperature: float = Form(0.2), max_email_chars: int = Form(16000), use_json_schema: str = Form(""),
        llm_api_key: str = Form(""),
    ):
        s = engine.settings
        if timezone not in available_timezones():
            return redirect("/settings", "Unknown timezone", error=True)
        s.timezone = timezone
        s.family_context = family_context
        s.children = [c.strip() for c in children.split(",") if c.strip()]
        s.scan_interval_minutes = max(1, min(1440, scan_interval_minutes))
        s.max_messages_per_scan = max(1, min(500, max_messages_per_scan))
        s.llm.base_url = base_url.strip()
        s.llm.model = model.strip()
        if reasoning_effort in ("off", "low", "high", "xhigh"):
            s.llm.reasoning_effort = reasoning_effort  # type: ignore[assignment]
        s.llm.temperature = max(0.0, min(2.0, temperature))
        s.llm.max_email_chars = max(2000, min(200000, max_email_chars))
        s.llm.use_json_schema = bool(use_json_schema)
        if llm_api_key:
            set_secret("llm_api_key", llm_api_key.strip())
        db.save_settings(s)
        reschedule()
        return redirect("/settings", "Settings saved.")

    @app.post("/settings/test-llm")
    def test_llm():
        s = engine.settings
        llm = LLMClient(s.llm)
        try:
            t0 = datetime.now()
            reply = llm.chat_json(
                [{"role": "user", "content": 'Reply with JSON {"ok": true, "model": "<your name>"}'}],
                {"type": "object", "properties": {"ok": {"type": "boolean"}, "model": {"type": "string"}}, "required": ["ok", "model"], "additionalProperties": False},
                max_tokens=200,
            )
            secs = (datetime.now() - t0).total_seconds()
            return redirect("/settings", f"Model answered in {secs:.1f}s: {json.dumps(reply)}")
        except Exception as e:
            return redirect("/settings", f"Model test failed: {e}", error=True)
        finally:
            llm.close()

    # ----------------------------------------------------------------- activity
    @app.get("/activity", response_class=HTMLResponse)
    def activity(request: Request):
        return render(
            request, "activity.html",
            runs=db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 50"),
            messages=db.query(
                "SELECT p.*, a.email FROM processed_messages p JOIN accounts a ON a.id=p.account_id ORDER BY processed_at DESC LIMIT 150"
            ),
        )

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
