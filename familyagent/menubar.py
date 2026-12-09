"""macOS menu bar wrapper (rumps). Runs the web server on a thread; scheduler in background."""
from __future__ import annotations

import logging
import threading
import webbrowser

import rumps

from .cli import make_server

log = logging.getLogger(__name__)


def run_menubar(engine, scheduler, port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    server = make_server(engine, scheduler, port)
    server.install_signal_handlers = lambda: None  # rumps owns the main thread
    threading.Thread(target=server.run, name="uvicorn", daemon=True).start()
    scheduler.start()

    class App(rumps.App):
        def __init__(self):
            super().__init__("Family Agent", title="👪", quit_button=None)
            self.status = rumps.MenuItem("Starting…")
            self.menu = [
                rumps.MenuItem("Open Family Agent", callback=lambda _: webbrowser.open(url)),
                None,
                self.status,
                rumps.MenuItem("Scan mail now", callback=lambda _: scheduler.run_scan_now()),
                rumps.MenuItem("Send WhatsApp digest now", callback=lambda _: scheduler.run_digest_now()),
                None,
                rumps.MenuItem("Quit", callback=self.quit),
            ]

        @rumps.timer(30)
        def refresh(self, _):
            n = engine.db.one("SELECT COUNT(*) n FROM obligations WHERE status='proposed'")["n"]
            self.title = f"👪 {n}" if n else "👪"
            nxt = scheduler.next_run("digest")
            self.status.title = f"{n} to review · next digest {nxt.strftime('%a %-I:%M %p')}" if nxt else f"{n} to review · digest off"

        def quit(self, _):
            scheduler.shutdown()
            server.should_exit = True
            rumps.quit_application()

    App().run()
