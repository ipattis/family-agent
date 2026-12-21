"""SQLite storage. One small file, plain SQL, safe to use from several threads."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import Settings, db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    scan_enabled INTEGER NOT NULL DEFAULT 1,
    -- Gmail search syntax, ANDed with the time window
    query TEXT NOT NULL DEFAULT '-category:promotions -category:social -in:chats',
    lookback_days INTEGER NOT NULL DEFAULT 14,
    last_scan_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL
);

-- A provider is chosen separately for each inbox and calendar. Existing
-- direct Google accounts require no migration. This table holds no tokens.
CREATE TABLE IF NOT EXISTS composio_connections (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    toolkit TEXT NOT NULL CHECK(toolkit IN ('gmail', 'googlecalendar')),
    owner TEXT NOT NULL,
    config_id TEXT NOT NULL,
    connection_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (account_id, toolkit)
);

CREATE TABLE IF NOT EXISTS processed_messages (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    relevant INTEGER NOT NULL DEFAULT 0,
    subject TEXT,
    summary TEXT,
    error TEXT,
    PRIMARY KEY (account_id, message_id)
);

CREATE TABLE IF NOT EXISTS obligations (
    id INTEGER PRIMARY KEY,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    message_id TEXT,
    thread_id TEXT,
    source_subject TEXT,
    source_from TEXT,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'event',          -- event | deadline | task
    start TEXT NOT NULL,                         -- ISO date or local ISO datetime
    end TEXT,
    all_day INTEGER NOT NULL DEFAULT 0,
    location TEXT,
    child TEXT,
    organization TEXT,
    notes TEXT,
    action_required TEXT,
    confidence REAL NOT NULL DEFAULT 0.5,
    status TEXT NOT NULL DEFAULT 'proposed',     -- proposed | approved | rejected | cancelled
    calendar_id TEXT,
    calendar_event_id TEXT,
    needs_sync INTEGER NOT NULL DEFAULT 1,
    sync_error TEXT,
    fingerprint TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    synced_at TEXT,
    digested_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_obligations_start ON obligations(start);
CREATE INDEX IF NOT EXISTS idx_obligations_fp ON obligations(fingerprint);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,             -- scan | sync | digest | push
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    detail TEXT
);

CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY,
    sent_at TEXT NOT NULL,
    provider TEXT,
    target TEXT,
    body TEXT,
    status TEXT NOT NULL,
    error TEXT
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str | None = None):
        self.path = str(path or db_path())
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)

    # -- low level -------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params))

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.lastrowid or cur.rowcount

    # -- settings --------------------------------------------------------
    def get_settings(self) -> Settings:
        row = self.one("SELECT json FROM settings WHERE id = 1")
        if not row:
            return Settings()
        return Settings.model_validate_json(row["json"])

    def save_settings(self, settings: Settings) -> None:
        self.execute(
            "INSERT INTO settings (id, json) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET json = excluded.json",
            (settings.model_dump_json(),),
        )

    # -- accounts --------------------------------------------------------
    def add_account(self, email: str, label: str = "") -> int:
        existing = self.one("SELECT id FROM accounts WHERE email = ?", (email,))
        if existing:
            return existing["id"]
        return self.execute(
            "INSERT INTO accounts (email, label, created_at) VALUES (?, ?, ?)",
            (email, label or email, utcnow()),
        )

    def accounts(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM accounts ORDER BY id")

    def account(self, account_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM accounts WHERE id = ?", (account_id,))

    # -- obligations -----------------------------------------------------
    def obligation(self, ob_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM obligations WHERE id = ?", (ob_id,))

    def insert_obligation(self, fields: dict[str, Any]) -> int:
        now = utcnow()
        fields = {**fields, "created_at": now, "updated_at": now}
        cols = ", ".join(fields)
        marks = ", ".join(f":{k}" for k in fields)
        return self.execute(f"INSERT INTO obligations ({cols}) VALUES ({marks})", fields)

    def update_obligation(self, ob_id: int, fields: dict[str, Any]) -> None:
        if not fields:
            return
        fields = {**fields, "updated_at": utcnow()}
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        self.execute(f"UPDATE obligations SET {sets} WHERE id = :_id", {**fields, "_id": ob_id})

    # -- runs ------------------------------------------------------------
    def start_run(self, kind: str) -> int:
        return self.execute("INSERT INTO runs (kind, started_at) VALUES (?, ?)", (kind, utcnow()))

    def finish_run(self, run_id: int, status: str, detail: Any = None) -> None:
        if not isinstance(detail, str) and detail is not None:
            detail = json.dumps(detail, default=str)
        self.execute(
            "UPDATE runs SET finished_at = ?, status = ?, detail = ? WHERE id = ?",
            (utcnow(), status, detail, run_id),
        )
