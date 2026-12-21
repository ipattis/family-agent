"""Entry points: `familyagent serve | scan | digest | doctor | token`.

`serve` is the always-on engine (scheduler + local JSON API) that the native
macOS app talks to.
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys

from .config import data_dir, log_dir


def setup_logging(verbose: bool = False) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh = logging.handlers.RotatingFileHandler(log_dir() / "familyagent.log", maxBytes=5_000_000, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.handlers[:] = [fh, sh]
    for noisy in ("googleapiclient.discovery_cache", "httpx", "apscheduler.executors.default"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def build():
    from .db import Database
    from .engine import Engine
    from .scheduler import Scheduler

    db = Database()
    engine = Engine(db)
    return db, engine, Scheduler(engine)


def make_server(engine, scheduler, port: int):
    import uvicorn

    from .web.api import create_app

    config = uvicorn.Config(create_app(engine, scheduler), host="127.0.0.1", port=port, log_level="warning")
    return uvicorn.Server(config)


def cmd_serve(args) -> None:
    db, engine, scheduler = build()
    port = args.port or engine.settings.ui_port
    scheduler.start()
    logging.info("Family Agent engine API on http://127.0.0.1:%s  (data: %s)", port, data_dir())
    try:
        make_server(engine, scheduler, port).run()
    finally:
        scheduler.shutdown()


def cmd_scan(args) -> None:
    _, engine, _ = build()
    print(json.dumps(engine.scan_all(), indent=2, default=str))


def cmd_digest(args) -> None:
    _, engine, _ = build()
    if args.preview:
        print(engine.preview_digest())
    else:
        print(json.dumps(engine.send_digest(force=True), indent=2))


def cmd_doctor(args) -> None:
    from . import calendar_sync
    from .llm import LLMClient
    from .whatsapp import make_sender

    db, engine, _ = build()
    s = engine.settings
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            res = fn()
            print(f"✅ {name}: {res}")
        except Exception as e:
            ok = False
            print(f"❌ {name}: {e}")

    print(f"Data dir: {data_dir()}")
    for a in db.accounts():
        check(f"Gmail {a['email']}", lambda a=a: engine.gmail_factory(a["email"]).users().getProfile(userId="me").execute()["messagesTotal"])
    if s.calendar.account_email:
        def check_calendar():
            calendars = calendar_sync.list_calendars(engine.calendar_factory(s.calendar.account_email))
            for calendar in calendars:
                if (calendar["id"] == s.calendar.calendar_id
                        or (s.calendar.calendar_id in ("", "primary") and calendar["primary"])):
                    return calendar["summary"]
            raise RuntimeError("No matching writable calendar")
        check("Calendar", check_calendar)
    check("LLM models", lambda: LLMClient(s.llm).list_models())
    if s.whatsapp.enabled:
        check("WhatsApp", lambda: make_sender(s.whatsapp).status())
    sys.exit(0 if ok else 1)


def cmd_token(args) -> None:
    from .web.api import api_token

    print(api_token())


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="familyagent", description="Family obligations agent")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    sp = sub.add_parser("serve", help="run the engine: scheduler + local API for the Mac app")
    sp.add_argument("--port", type=int)
    sp.set_defaults(fn=cmd_serve)
    sub.add_parser("token", help="print the local API token").set_defaults(fn=cmd_token)
    sub.add_parser("scan", help="scan mail once and exit").set_defaults(fn=cmd_scan)
    sp = sub.add_parser("digest", help="send the WhatsApp digest now")
    sp.add_argument("--preview", action="store_true", help="print instead of sending")
    sp.set_defaults(fn=cmd_digest)
    sub.add_parser("doctor", help="check every connection").set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    setup_logging(args.verbose)
    if not getattr(args, "fn", None):
        args = p.parse_args(["serve", *(argv or [])])
    args.fn(args)
