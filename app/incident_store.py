"""SQLite incident ledger and transactional outbox for the local control plane.

One connection per short transaction, WAL, and unique event/deduplication IDs.
The API can accept incidents while Redis is unavailable without losing events.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class IncidentStore:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY, dedupe_key TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL, severity TEXT NOT NULL, source TEXT NOT NULL,
                    status TEXT NOT NULL, labels TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY, incident_id TEXT NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL, created_at REAL NOT NULL,
                    published_id TEXT, published_at REAL,
                    FOREIGN KEY(incident_id) REFERENCES incidents(id)
                );
                CREATE INDEX IF NOT EXISTS outbox_pending ON events(published_id, created_at);
                CREATE TABLE IF NOT EXISTS deliveries (
                    event_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL, error TEXT, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS actions (
                    id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, event_id TEXT UNIQUE NOT NULL,
                    action TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT OR IGNORE INTO settings VALUES ('mode', 'observe');
            """)
            if "published_at" not in {row["name"] for row in db.execute("PRAGMA table_info(events)")}:
                db.execute("ALTER TABLE events ADD COLUMN published_at REAL")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _event(db, incident_id: str, kind: str, payload: dict) -> str:
        event_id = str(uuid.uuid4())
        row = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        payload = {"incident": IncidentStore.decode(row), **payload}
        db.execute(
            "INSERT INTO events (id,incident_id,kind,payload,created_at) VALUES (?,?,?,?,?)",
            (event_id, incident_id, kind, json.dumps(payload), time.time()),
        )
        return event_id

    def create(
        self, title: str, severity: str, source: str, labels: dict, dedupe_key: str, resolved: bool = False
    ) -> tuple[dict, bool]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM incidents WHERE dedupe_key=?", (dedupe_key,)).fetchone()
            if existing:
                if resolved and existing["status"] != "resolved":
                    db.execute(
                        "UPDATE incidents SET status='resolved', updated_at=? WHERE id=?",
                        (time.time(), existing["id"]),
                    )
                    self._event(db, existing["id"], "incident.resolved", {"reason": "source_resolved"})
                row = db.execute("SELECT * FROM incidents WHERE id=?", (existing["id"],)).fetchone()
                return self.decode(row), False
            incident_id, now = str(uuid.uuid4()), time.time()
            db.execute(
                "INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    incident_id,
                    dedupe_key,
                    title,
                    severity,
                    source,
                    "resolved" if resolved else "open",
                    json.dumps(labels),
                    now,
                    now,
                ),
            )
            self._event(db, incident_id, "incident.resolved" if resolved else "incident.opened", {})
            row = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
            return self.decode(row), True

    @staticmethod
    def decode(row):
        if row is None:
            return None
        result = dict(row)
        for key in ("labels", "payload", "detail"):
            if key in result:
                result[key] = json.loads(result[key])
        return result

    def get(self, incident_id: str):
        with self.connection() as db:
            row = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
            return self.decode(row)

    def list(self, table: str, limit: int = 100):
        # Callers only select from this constant allowlist; no SQL identifiers from HTTP input.
        queries = {
            "incidents": "SELECT * FROM incidents ORDER BY created_at DESC LIMIT ?",
            "events": "SELECT * FROM events ORDER BY created_at DESC LIMIT ?",
            "actions": "SELECT * FROM actions ORDER BY created_at DESC LIMIT ?",
        }
        with self.connection() as db:
            return [self.decode(row) for row in db.execute(queries[table], (limit,))]

    def transition(self, incident_id: str, status: str, reason: str):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
            if row is None:
                raise KeyError(incident_id)
            if row["status"] == "resolved" and status != "resolved":
                raise ValueError("resolved incidents cannot be reopened; create a new occurrence")
            db.execute(
                "UPDATE incidents SET status=?, updated_at=? WHERE id=?", (status, time.time(), incident_id)
            )
            kind = "incident.retry" if status == "open" else "incident." + status
            self._event(db, incident_id, kind, {"reason": reason})
        return self.get(incident_id)

    def pending(self):
        with self.connection() as db:
            return [
                self.decode(row)
                for row in db.execute(
                    """SELECT * FROM events WHERE published_id IS NULL OR (
                    coalesce(published_at,0) < ? AND NOT EXISTS (
                        SELECT 1 FROM deliveries WHERE deliveries.event_id=events.id
                        AND deliveries.state IN ('done','dead')
                    )) ORDER BY created_at LIMIT 100""",
                    (time.time() - 30,),
                )
            ]

    def event(self, event_id: str):
        with self.connection() as db:
            return self.decode(db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone())

    def published(self, event_id: str, stream_id: str):
        with self.connection() as db:
            db.execute(
                "UPDATE events SET published_id=?,published_at=? WHERE id=?",
                (stream_id, time.time(), event_id),
            )

    def mode(self, value: str | None = None) -> str:
        if value is not None and value not in {"observe", "automatic"}:
            raise ValueError("unknown mode")
        with self.connection() as db:
            if value is not None:
                db.execute("UPDATE settings SET value=? WHERE key='mode'", (value,))
            return db.execute("SELECT value FROM settings WHERE key='mode'").fetchone()[0]

    def begin_delivery(self, event_id: str) -> int:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM deliveries WHERE event_id=?", (event_id,)).fetchone()
            if row and row["state"] in {"done", "dead"}:
                return 0
            attempt = (row["attempts"] if row else 0) + 1
            db.execute(
                "INSERT OR REPLACE INTO deliveries VALUES (?,?,?,NULL,?)",
                (event_id, attempt, "processing", time.time()),
            )
            return attempt

    def finish_delivery(self, event_id: str, state: str = "done", error: str | None = None):
        with self.connection() as db:
            db.execute(
                "UPDATE deliveries SET state=?,error=?,updated_at=? WHERE event_id=?",
                (state, error, time.time(), event_id),
            )

    def action(self, event_id: str, incident_id: str, status: str, detail: dict):
        now = time.time()
        with self.connection() as db:
            db.execute(
                """INSERT INTO actions VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(event_id) DO UPDATE SET status=excluded.status,
                detail=excluded.detail, updated_at=excluded.updated_at""",
                (
                    str(uuid.uuid4()),
                    incident_id,
                    event_id,
                    "recover_local_fault",
                    status,
                    json.dumps(detail),
                    now,
                    now,
                ),
            )

    def recent_success(self, cooldown: float) -> bool:
        with self.connection() as db:
            return (
                db.execute(
                    "SELECT 1 FROM actions WHERE status='succeeded' AND updated_at>? LIMIT 1",
                    (time.time() - cooldown,),
                ).fetchone()
                is not None
            )

    def stats(self):
        with self.connection() as db:
            return {
                "incidents": dict(db.execute("SELECT status,count(*) FROM incidents GROUP BY status")),
                "actions": dict(db.execute("SELECT status,count(*) FROM actions GROUP BY status")),
                "outbox_pending": db.execute(
                    "SELECT count(*) FROM events WHERE published_id IS NULL"
                ).fetchone()[0],
                "deliveries": dict(db.execute("SELECT state,count(*) FROM deliveries GROUP BY state")),
            }
