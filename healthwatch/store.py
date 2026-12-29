"""SQLite history: enough to answer 'was it down last night?' honestly."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from .checks import CheckResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    status_code INTEGER,
    latency_ms  REAL NOT NULL,
    attempts    INTEGER NOT NULL,
    error       TEXT,
    checked_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_results_name ON results(name, checked_at);
"""


@dataclass
class CheckState:
    name: str
    ok: bool
    changed: bool  # True when the previous result had a different verdict
    since: float


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def record(self, result: CheckResult) -> CheckState:
        previous = self.conn.execute(
            "SELECT ok FROM results WHERE name = ? ORDER BY checked_at DESC, id DESC LIMIT 1",
            (result.name,),
        ).fetchone()
        self.conn.execute(
            "INSERT INTO results (name, url, ok, status_code, latency_ms, attempts, error, checked_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                result.name,
                result.url,
                int(result.ok),
                result.status_code,
                result.latency_ms,
                result.attempts,
                result.error,
                result.checked_at,
            ),
        )
        self.conn.commit()

        changed = previous is not None and bool(previous["ok"]) != result.ok
        since_row = self.conn.execute(
            "SELECT MIN(checked_at) AS since FROM results WHERE name = ? AND ok = ?"
            " AND checked_at > COALESCE((SELECT MAX(checked_at) FROM results WHERE name = ? AND ok != ?), 0)",
            (result.name, int(result.ok), result.name, int(result.ok)),
        ).fetchone()
        since = float(since_row["since"] or result.checked_at)
        return CheckState(result.name, result.ok, changed, since)

    def uptime(self, name: str, since: float) -> tuple[int, int]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS total, SUM(ok) AS ok FROM results WHERE name = ? AND checked_at >= ?",
            (name, since),
        ).fetchone()
        return int(row["ok"] or 0), int(row["total"] or 0)

    def recent(self, limit: int = 50) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM results ORDER BY checked_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()

    def purge(self, older_than_days: int) -> int:
        cutoff = time.time() - older_than_days * 86400
        cursor = self.conn.execute("DELETE FROM results WHERE checked_at < ?", (cutoff,))
        self.conn.commit()
        return cursor.rowcount
