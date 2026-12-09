"""Background jobs: periodic mail scan and the WhatsApp digest on the user's cadence."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .engine import Engine

log = logging.getLogger(__name__)

PRESETS = {
    "daily": "Every day",
    "weekdays": "Weekdays (Mon–Fri)",
    "weekly": "Once a week",
    "twice_daily": "Twice a day",
    "custom": "Custom cron",
}
DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def cadence_to_cron(preset: str, time_hhmm: str = "07:00", weekday: str = "sun", second_time: str = "17:00", custom: str = "") -> str:
    h, m = (int(x) for x in time_hhmm.split(":"))
    if preset == "daily":
        return f"{m} {h} * * *"
    if preset == "weekdays":
        return f"{m} {h} * * mon-fri"
    if preset == "weekly":
        if weekday not in DOW:
            raise ValueError("bad weekday")
        return f"{m} {h} * * {weekday}"
    if preset == "twice_daily":
        h2, m2 = (int(x) for x in second_time.split(":"))
        if m2 != m:
            raise ValueError("Twice-daily times must share the same minute (use custom cron otherwise)")
        return f"{m} {h},{h2} * * *"
    if preset == "custom":
        validate_cron(custom)
        return custom.strip()
    raise ValueError(f"unknown cadence {preset}")


def cron_to_cadence(expr: str) -> dict:
    """Best-effort reverse of cadence_to_cron, for pre-filling the form."""
    out = {"preset": "custom", "time": "07:00", "weekday": "sun", "second_time": "17:00"}
    parts = expr.split()
    if len(parts) != 5 or not parts[0].isdigit():
        return out
    m, h, dom, mon, dow = parts
    hours = h.split(",")
    if not all(x.isdigit() for x in hours) or dom != "*" or mon != "*":
        return out
    out["time"] = f"{int(hours[0]):02d}:{int(m):02d}"
    if len(hours) == 2 and dow == "*":
        out.update(preset="twice_daily", second_time=f"{int(hours[1]):02d}:{int(m):02d}")
    elif len(hours) == 1 and dow == "*":
        out["preset"] = "daily"
    elif len(hours) == 1 and dow == "mon-fri":
        out["preset"] = "weekdays"
    elif len(hours) == 1 and dow in DOW:
        out.update(preset="weekly", weekday=dow)
    return out


def validate_cron(expr: str, tz: str = "UTC") -> CronTrigger:
    try:
        return CronTrigger.from_crontab(expr.strip(), timezone=ZoneInfo(tz))
    except ValueError as e:
        raise ValueError(f"Invalid cron expression {expr!r}: {e}") from e


def next_runs(expr: str, tz: str, n: int = 3) -> list[datetime]:
    trig = validate_cron(expr, tz)
    out, prev = [], None
    now = datetime.now(ZoneInfo(tz))
    for _ in range(n):
        nxt = trig.get_next_fire_time(prev, prev + timedelta(seconds=1) if prev else now)
        if nxt is None:
            break
        out.append(nxt)
        prev = nxt
    return out


class Scheduler:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600})

    def start(self) -> None:
        self.apply_settings()
        self.sched.start()
        # first scan shortly after launch
        self.sched.add_job(self._scan, "date", run_date=datetime.now() + timedelta(seconds=20), id="scan_boot", replace_existing=True)

    def shutdown(self) -> None:
        self.sched.shutdown(wait=False)

    def apply_settings(self) -> None:
        s = self.engine.settings
        tz = ZoneInfo(s.timezone)
        self.sched.add_job(
            self._scan, IntervalTrigger(minutes=max(1, s.scan_interval_minutes), timezone=tz),
            id="scan", replace_existing=True,
        )
        if s.whatsapp.enabled and s.whatsapp.target:
            try:
                trig = validate_cron(s.whatsapp.cron, s.timezone)
                self.sched.add_job(self._digest, trig, id="digest", replace_existing=True)
            except ValueError:
                log.error("invalid digest cron %r; digest not scheduled", s.whatsapp.cron)
        elif self.sched.get_job("digest"):
            self.sched.remove_job("digest")

    def next_run(self, job_id: str) -> datetime | None:
        job = self.sched.get_job(job_id)
        return getattr(job, "next_run_time", None) if job else None

    def run_scan_now(self) -> None:
        self.sched.add_job(self._scan, "date", run_date=datetime.now(), id="scan_now", replace_existing=True)

    def run_digest_now(self) -> None:
        self.sched.add_job(lambda: self.engine.send_digest(force=True), "date", run_date=datetime.now(), id="digest_now", replace_existing=True)

    def _scan(self) -> None:
        try:
            log.info("scan finished: %s", self.engine.scan_all())
        except Exception:
            log.exception("scan job failed")

    def _digest(self) -> None:
        log.info("digest: %s", self.engine.send_digest())
