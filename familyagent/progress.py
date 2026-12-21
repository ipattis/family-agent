"""Live progress of the mail scan, for the app's activity view.

The scan runs on a scheduler thread and writes here; API threads read snapshots. It is
kept in memory only: after an engine restart the app falls back to the runs table.
"""
from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timezone

RECENT = 12  # emails kept in the "recent" list, newest first
OUTCOMES = ("created", "updated", "cancelled")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _blank() -> dict:
    return {
        "running": False,
        # idle | finding (listing new mail) | reading (model reading emails) | calendar | finished | failed
        "phase": "idle",
        "run_id": None,
        "started_at": None,
        "finished_at": None,
        "account": None,
        "account_index": 0,  # 1-based position of the account being scanned
        "account_count": 0,
        "finding_errors": 0,  # accounts whose mail could not be listed
        "message_index": 0,  # emails finished in the current account
        "message_count": 0,  # new emails found in the current account
        "current_subject": None,
        "current_step": None,  # fetching | reading | saving
        "current_since": None,
        "counts": {"messages": 0, "relevant": 0, "created": 0, "updated": 0, "cancelled": 0, "errors": 0},
        "seconds_per_message": None,
        "calendar": None,  # calendar sync result once that step has run
        "recent": [],
        "error": None,
    }


class ScanProgress:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._s = _blank()
        self._email_t0: float | None = None
        self._email_seconds = 0.0

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._s)

    def _set(self, **fields) -> None:
        with self._lock:
            self._s.update(fields)

    def begin(self, run_id: int, account_count: int) -> None:
        with self._lock:
            self._s = _blank()
            self._s.update(running=True, phase="finding", run_id=run_id, started_at=_now(), account_count=account_count)
            self._email_seconds = 0.0

    def account(self, email: str, index: int) -> None:
        self._set(phase="finding", account=email, account_index=index, message_index=0, message_count=0)

    def found(self, count: int) -> None:
        self._set(phase="reading", message_count=count)

    def email_step(self, step: str, subject: str | None = None) -> None:
        with self._lock:
            if step == "fetching":
                self._email_t0 = time.monotonic()
                self._s.update(current_subject=None, current_since=_now())
            if subject is not None:
                self._s["current_subject"] = subject
            self._s["current_step"] = step

    def email_done(self, subject: str | None, relevant: bool, outcome: dict, error: str | None) -> None:
        with self._lock:
            s = self._s
            secs = time.monotonic() - self._email_t0 if self._email_t0 is not None else 0.0
            self._email_t0 = None
            c = s["counts"]
            c["messages"] += 1
            c["relevant"] += int(relevant)
            c["errors"] += int(error is not None)
            for k in OUTCOMES:
                c[k] += outcome.get(k, 0)
            self._email_seconds += secs
            s["seconds_per_message"] = round(self._email_seconds / c["messages"], 2)
            s["message_index"] += 1
            s["recent"].insert(0, {
                "subject": subject, "account": s["account"], "relevant": relevant,
                **{k: outcome.get(k, 0) for k in OUTCOMES},
                "error": error, "seconds": round(secs, 2), "finished_at": _now(),
            })
            del s["recent"][RECENT:]
            s.update(current_subject=None, current_step=None, current_since=None)

    def account_failed(self, email: str, error: str) -> None:
        with self._lock:
            # A failed lookup never reaches email_done. A failure while reading
            # (e.g. the model going offline) is already counted there.
            if self._s["phase"] == "finding":
                self._s["finding_errors"] += 1
                self._s["counts"]["errors"] += 1
            self._s["error"] = f"{email}: {error}"[:500]

    def calendar(self) -> None:
        self._set(phase="calendar", account=None, current_subject=None, current_step=None, current_since=None)

    def calendar_done(self, result: dict) -> None:
        with self._lock:
            self._s["calendar"] = result
            self._s["counts"]["errors"] += result.get("errors", 0)
            if result.get("error"):
                prior = self._s["error"]
                self._s["error"] = " ".join(filter(None, (prior, result["error"])))[:500]

    def end(self, ok: bool, error: str | None = None) -> None:
        with self._lock:
            self._s.update(running=False, phase="finished" if ok else "failed", finished_at=_now(),
                           current_subject=None, current_step=None, current_since=None)
            if error:
                self._s["error"] = error[:500]
