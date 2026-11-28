"""SQLite aggregate transactions and an append-only exact double-entry journal.

The account aggregate contains intents, resource reservations and dispatch outbox
in ONE durable record. Every change and journal posting commits atomically. This
single-writer local design deliberately avoids eventual consistency across those
records. Commands/events have separate unique indexes for durable idempotency.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .domain import DomainError, amount, canonical, decimal, digest

SCHEMA_VERSION = 1
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS account_state (
 id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS commands (
 command_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, response TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS consumed_events (
 event_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, kind TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
 event_id TEXT PRIMARY KEY, at TEXT NOT NULL, reason TEXT NOT NULL,
 currency TEXT NOT NULL CHECK(currency='USD'), postings TEXT NOT NULL,
 evidence_hash TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS journal_no_update BEFORE UPDATE ON journal
BEGIN SELECT RAISE(ABORT,'journal is append only'); END;
CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journal
BEGIN SELECT RAISE(ABORT,'journal is append only'); END;
"""


class Store:
    def __init__(self, path: Path, *, fault=None):
        self.path = Path(path)
        self.fault = fault
        self.conn = sqlite3.connect(self.path, timeout=5, isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, SCHEMA_VERSION):
            self.conn.close()
            raise DomainError("UNSUPPORTED_DATABASE_SCHEMA")
        self.conn.executescript(SCHEMA_SQL)
        if not self.conn.execute("SELECT version FROM schema_version").fetchone():
            self.conn.execute("INSERT INTO schema_version VALUES (?)", (SCHEMA_VERSION,))
        if self.conn.execute("SELECT version FROM schema_version").fetchone()[0] != SCHEMA_VERSION:
            self.conn.close()
            raise DomainError("UNSUPPORTED_DATABASE_SCHEMA")
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def read(self, *, separate=False) -> dict | None:
        conn = sqlite3.connect(self.path, isolation_level=None) if separate else self.conn
        try:
            row = conn.execute("SELECT payload,sha256 FROM account_state WHERE id=1").fetchone()
            if row is None:
                return None
            state = json.loads(row[0])
            if digest(state) != row[1]:
                raise DomainError("STATE_INTEGRITY_FAILURE")
            return state
        finally:
            if separate:
                conn.close()

    @contextmanager
    def transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            state = self.read() or {}
            yield state
            if self.fault:
                self.fault("before_commit", state)
            state["state_version"] = state.get("state_version", 0) + 1
            self.conn.execute("INSERT INTO account_state(id,payload,sha256) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,sha256=excluded.sha256", (canonical(state), digest(state)))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def post(self, event_id: str, at: str, reason: str, postings: list[dict], evidence: Any):
        values = [{"account": p["account"], "amount": amount(p["amount"])} for p in postings]
        if sum((decimal(p["amount"]) for p in values), decimal("0")) != 0:
            raise DomainError("UNBALANCED_JOURNAL")
        row = self.conn.execute("SELECT evidence_hash FROM journal WHERE event_id=?", (event_id,)).fetchone()
        fingerprint = digest({"postings": values, "evidence": evidence})
        if row:
            if row[0] != fingerprint:
                raise DomainError("JOURNAL_EVENT_CONFLICT")
            return False
        self.conn.execute("INSERT INTO journal VALUES (?,?,?,?,?,?)", (event_id, at, reason, "USD", canonical(values), fingerprint))
        return True

    def journal(self, *, separate=False) -> list[dict]:
        conn = sqlite3.connect(self.path, isolation_level=None) if separate else self.conn
        try:
            return [{"event_id": row[0], "at": row[1], "reason": row[2], "currency": row[3], "postings": json.loads(row[4])} for row in conn.execute("SELECT event_id,at,reason,currency,postings FROM journal ORDER BY rowid")]
        finally:
            if separate:
                conn.close()

    def journal_balances(self) -> dict:
        balances = {}
        for entry in self.journal():
            for posting in entry["postings"]:
                name = posting["account"]
                balances[name] = balances.get(name, decimal("0")) + decimal(posting["amount"])
        return {name: amount(value) for name, value in balances.items()}

    def command(self, key: str):
        row = self.conn.execute("SELECT request_hash,response FROM commands WHERE command_id=?", (key,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def save_command(self, key: str, request_hash: str, response: dict):
        self.conn.execute("INSERT INTO commands VALUES(?,?,?)", (key, request_hash, canonical(response)))

    def consume(self, key: str, payload: dict) -> bool:
        row = self.conn.execute("SELECT payload_hash FROM consumed_events WHERE event_id=?", (key,)).fetchone()
        hashed = digest(payload)
        if row:
            if row[0] != hashed:
                raise DomainError("EVENT_ID_CONFLICT")
            return False
        self.conn.execute("INSERT INTO consumed_events VALUES(?,?,?)", (key, hashed, str(payload.get("kind", "unknown"))))
        return True

    def backup(self, destination: Path):
        destination = Path(destination)
        if destination.resolve() == self.path.resolve() or destination.exists():
            raise DomainError("BACKUP_DESTINATION_EXISTS")
        destination.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(destination)
        try:
            self.conn.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise DomainError("BACKUP_INTEGRITY_FAILURE")
        finally:
            target.close()

    def close(self):
        self.conn.close()
