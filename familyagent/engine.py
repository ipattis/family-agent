"""The orchestrator: scan mail -> extract -> store -> sync calendar -> digest.

External services are created through factories so tests can substitute fakes.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from . import calendar_sync, digest, gmail, google_auth
from .config import Settings
from .db import Database, utcnow
from .extractor import Extracted, extract, fingerprint
from .llm import LLMClient, LLMError
from .progress import ScanProgress
from .school import check_item, pupils
from .whatsapp import WhatsAppSender, make_sender

log = logging.getLogger(__name__)

SYNC_FIELDS = ("title", "kind", "start", "end", "all_day", "location", "child", "organization", "notes", "action_required")


class Engine:
    def __init__(
        self,
        db: Database,
        gmail_factory: Callable[[str], object] = google_auth.gmail_service,
        calendar_factory: Callable[[str], object] = google_auth.calendar_service,
        llm_factory: Callable[[Settings], LLMClient] | None = None,
        whatsapp_factory: Callable[[Settings], WhatsAppSender] | None = None,
    ):
        self.db = db
        self.gmail_factory = gmail_factory
        self.calendar_factory = calendar_factory
        self.llm_factory = llm_factory or (lambda s: LLMClient(s.llm))
        self.whatsapp_factory = whatsapp_factory or (lambda s: make_sender(s.whatsapp))
        self._scan_lock = threading.Lock()
        self._digest_lock = threading.Lock()
        self.progress = ScanProgress()

    @property
    def settings(self) -> Settings:
        return self.db.get_settings()

    # ------------------------------------------------------------------ scan
    def known_obligations(self, today: date, settings: Settings) -> list[dict]:
        rows = self.db.query(
            "SELECT id, title, start, child, organization, notes FROM obligations "
            "WHERE status IN ('approved', 'proposed') AND substr(start, 1, 10) >= ? "
            "ORDER BY start LIMIT 80",
            (today.isoformat(),),
        )
        roster = pupils(settings)
        known = []
        for row in rows:
            item = dict(row)
            item.update(check_item(item, roster))
            item.pop("notes")
            known.append(item)
        return known

    def apply(self, ex: Extracted, account_id: int | None, doc, settings: Settings) -> tuple[str, int | None]:
        """Store one extracted item. Returns (what happened, obligation id)."""
        target = self.db.obligation(ex.existing_id) if ex.existing_id else None
        fields = {k: getattr(ex, k) for k in SYNC_FIELDS}
        fields["all_day"] = int(ex.all_day)
        roster = pupils(settings)
        review = None
        if target is None and ex.action != "cancel":
            # Resolve the child before deduplication and calendar approval.
            fixes = check_item(fields, roster)
            review = fixes.pop("status", None)
            fields.update(fixes)
        fp = fingerprint(ex.title, ex.start, fields["child"])
        if target is None:
            target = self.db.one(
                "SELECT * FROM obligations WHERE fingerprint = ? AND status != 'rejected' ORDER BY id LIMIT 1", (fp,)
            )

        if ex.action == "cancel":
            if target is None or target["status"] in ("cancelled", "rejected"):
                return "ignored", None
            self.db.update_obligation(target["id"], {"status": "cancelled", "needs_sync": 1})
            return "cancelled", target["id"]

        if target is not None:
            if target["status"] == "rejected":
                return "ignored", target["id"]
            explicit = ex.action == "update" and ex.existing_id == target["id"]
            if explicit:
                changed = {k: v for k, v in fields.items() if target[k] != v and v not in (None, "")}
            else:
                # Same obligation mentioned again (reminder email etc.): only fill gaps.
                changed = {k: v for k, v in fields.items() if target[k] in (None, "") and v not in (None, "")}
            # Updates may retain an earlier child, restriction or to-do.
            changed.update(check_item({**dict(target), **changed}, roster))
            if not changed:
                return "duplicate", target["id"]
            changed.update({"fingerprint": fingerprint(changed.get("title", target["title"]), changed.get("start", target["start"]), changed.get("child", target["child"])), "needs_sync": 1, "confidence": max(ex.confidence, target["confidence"])})
            if target["status"] == "cancelled" and "status" not in changed:
                changed["status"] = "approved" if self._auto(ex, settings) else "proposed"
            self.db.update_obligation(target["id"], changed)
            return "updated", target["id"]

        status = review or ("approved" if self._auto(ex, settings) else "proposed")
        ob_id = self.db.insert_obligation(
            {
                **fields,
                "account_id": account_id,
                "message_id": doc.message_id if doc else None,
                "thread_id": doc.thread_id if doc else None,
                "source_subject": doc.subject if doc else None,
                "source_from": doc.sender if doc else None,
                "confidence": ex.confidence,
                "status": status,
                "fingerprint": fp,
                "needs_sync": 1,
            }
        )
        return "created", ob_id

    @staticmethod
    def _auto(ex: Extracted, settings: Settings) -> bool:
        return settings.calendar.mode == "auto" and ex.confidence >= settings.calendar.auto_confidence_threshold

    def scan_account(self, account, settings: Settings, llm: LLMClient) -> dict:
        stats = {"messages": 0, "relevant": 0, "created": 0, "updated": 0, "cancelled": 0, "errors": 0}
        service = self.gmail_factory(account["email"])
        scan_started = datetime.now(timezone.utc)
        since = gmail.scan_window_start(account["last_scan_at"], account["lookback_days"])
        ids = gmail.list_message_ids(service, gmail.build_query(account["query"], since), settings.max_messages_per_scan)
        done = {
            r["message_id"]
            for r in self.db.query("SELECT message_id FROM processed_messages WHERE account_id = ?", (account["id"],))
        }
        today = datetime.now(ZoneInfo(settings.timezone)).date()
        # Oldest first so follow-up emails ("time changed!") are applied after the original.
        pending = list(reversed([m for m in ids if m not in done]))
        self.progress.found(len(pending))
        for mid in pending:
            stats["messages"] += 1
            subject, summary, relevant, err = None, None, 0, None
            outcome = {"created": 0, "updated": 0, "cancelled": 0}
            self.progress.email_step("fetching")
            try:
                doc = gmail.fetch_message(service, mid)
                subject = doc.subject
                self.progress.email_step("reading", subject)
                result = extract(llm, doc, settings, self.known_obligations(today, settings), today)
                summary, relevant = result.summary, int(result.relevant)
                stats["relevant"] += relevant
                self.progress.email_step("saving")
                for ex in result.obligations:
                    what, _ = self.apply(ex, account["id"], doc, settings)
                    if what in stats:
                        stats[what] += 1
                    if what in outcome:
                        outcome[what] += 1
            except Exception as e:
                log.exception("failed to process message %s", mid)
                stats["errors"] += 1
                err = str(e)[:500]
                if isinstance(e, LLMError):
                    # Model server down: don't mark processed, retry next scan.
                    self.progress.email_done(subject, False, outcome, err)
                    raise
            self.db.execute(
                "INSERT OR REPLACE INTO processed_messages (account_id, message_id, processed_at, relevant, subject, summary, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (account["id"], mid, utcnow(), relevant, subject, summary, err),
            )
            self.progress.email_done(subject, bool(relevant), outcome, err)
        self.db.execute(
            "UPDATE accounts SET last_scan_at = ?, last_error = NULL WHERE id = ?",
            (scan_started.isoformat(timespec="seconds"), account["id"]),
        )
        return stats

    def scan_all(self) -> dict:
        if not self._scan_lock.acquire(blocking=False):
            return {"skipped": "scan already running"}
        run_id = self.db.start_run("scan")
        totals: dict = {}
        status = "ok"
        try:
            settings = self.settings
            accounts = self.db.query("SELECT * FROM accounts WHERE scan_enabled = 1")
            self.progress.begin(run_id, len(accounts))
            llm = self.llm_factory(settings)
            try:
                for i, acct in enumerate(accounts, 1):
                    self.progress.account(acct["email"], i)
                    try:
                        s = self.scan_account(acct, settings, llm)
                        for k, v in s.items():
                            totals[k] = totals.get(k, 0) + v
                    except Exception as e:
                        status = "error"
                        log.exception("scan failed for %s", acct["email"])
                        self.db.execute("UPDATE accounts SET last_error = ? WHERE id = ?", (str(e)[:500], acct["id"]))
                        totals.setdefault("account_errors", []).append(f"{acct['email']}: {e}")
                        self.progress.account_failed(acct["email"], str(e))
            finally:
                if hasattr(llm, "close"):
                    llm.close()
            self.progress.calendar()
            totals["calendar"] = self.sync_calendar()
            self.progress.calendar_done(totals["calendar"])
            return totals
        except Exception as e:
            status = "error"
            totals["error"] = str(e)
            raise
        finally:
            self.db.finish_run(run_id, status, totals)
            self.progress.end(status == "ok", totals.get("error"))
            self._scan_lock.release()

    # -------------------------------------------------------------- calendar
    def sync_calendar(self) -> dict:
        settings = self.settings
        cal = settings.calendar
        if not (cal.account_email and cal.calendar_id):
            return {"skipped": "no calendar configured"}
        service = self.calendar_factory(cal.account_email)
        return calendar_sync.sync_pending(self.db, settings, service, cal.account_email)

    # ---------------------------------------------------------------- digest
    def preview_digest(self) -> str:
        settings = self.settings
        text, _ = digest.build_digest(self.db, settings, llm=None)
        return text

    def send_digest(self, force: bool = False) -> dict:
        with self._digest_lock:
            settings = self.settings
            wa = settings.whatsapp
            if not wa.enabled and not force:
                return {"skipped": "WhatsApp digest disabled"}
            run_id = self.db.start_run("digest")
            llm = self.llm_factory(settings) if wa.use_llm_summary else None
            body, data = "", None
            try:
                body, data = digest.build_digest(self.db, settings, llm)
                if wa.skip_if_empty and not data["items"] and not data["cancelled"] and not force:
                    self.db.finish_run(run_id, "ok", "nothing to send")
                    return {"skipped": "nothing upcoming"}
                self.whatsapp_factory(settings).send(wa.target, body)
                digest.record(self.db, settings, body, "sent", None, data)
                self.db.finish_run(run_id, "ok", {"chars": len(body)})
                return {"sent": True, "chars": len(body)}
            except Exception as e:
                log.exception("digest failed")
                digest.record(self.db, settings, body, "error", str(e)[:500], None)
                self.db.finish_run(run_id, "error", str(e))
                return {"sent": False, "error": str(e)}
            finally:
                if llm is not None and hasattr(llm, "close"):
                    llm.close()
