"""Issue #5: fetched postings in SQLite, with provenance (source, board, posting ID, URL, fetch date, hash).

On the server the database lives on the /data volume (COVERAGE_DB=/data/coverage.db, set in the
Dockerfile). Locally it defaults to coverage/data/local/coverage.db, which git ignores.

Only the fetch tool writes here. The web server only reads, and never creates the file.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path(os.environ.get("COVERAGE_DB", Path(__file__).resolve().parent / "data" / "local" / "coverage.db"))
FIELDS = ("source_id", "board", "posting_id", "company", "title", "location", "url",
          "fetched_at", "content_hash", "text")

SCHEMA = """
CREATE TABLE IF NOT EXISTS postings (
    source_id TEXT NOT NULL, board TEXT NOT NULL, posting_id TEXT NOT NULL,
    company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL, url TEXT NOT NULL,
    fetched_at TEXT NOT NULL, content_hash TEXT NOT NULL, text TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    PRIMARY KEY (source_id, board, posting_id)
);
CREATE TABLE IF NOT EXISTS fetch_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
    boards TEXT NOT NULL, result TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PostingStore:
    def __init__(self, path: Path | str = DEFAULT_DB):
        self.path = Path(path)

    # ---- writing (fetch tool only) ----

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        return conn

    def replace_board(self, conn: sqlite3.Connection, source_id: str, board: str,
                      postings: list[dict]) -> dict:
        """Make the stored postings for one board equal `postings` (one successful fetch).

        New IDs are added, changed ones updated, IDs gone from the board removed. A posting
        whose text, title, location or URL is unchanged only gets its fetched_at refreshed.
        Call this only after a fetch succeeded: a failed fetch must never reach here.
        """
        stored = {row[0]: row[1:] for row in conn.execute(
            "SELECT posting_id, content_hash, title, location, url FROM postings "
            "WHERE source_id = ? AND board = ?", (source_id, board))}
        added = updated = 0
        seen = set()
        for p in postings:
            seen.add(p["posting_id"])
            values = tuple(p[f] for f in FIELDS)
            old = stored.get(p["posting_id"])
            if old is None:
                conn.execute(f"INSERT INTO postings ({', '.join(FIELDS)}, first_seen) "
                             f"VALUES ({', '.join('?' * len(FIELDS))}, ?)", (*values, p["fetched_at"]))
                added += 1
            else:
                if old != (p["content_hash"], p["title"], p["location"], p["url"]):
                    updated += 1
                conn.execute(f"UPDATE postings SET {', '.join(f + ' = ?' for f in FIELDS)} "
                             "WHERE source_id = ? AND board = ? AND posting_id = ?",
                             (*values, source_id, board, p["posting_id"]))
        gone = [pid for pid in stored if pid not in seen]
        conn.executemany("DELETE FROM postings WHERE source_id = ? AND board = ? AND posting_id = ?",
                         [(source_id, board, pid) for pid in gone])
        return {"added": added, "updated": updated, "removed": len(gone)}

    def log_run(self, conn: sqlite3.Connection, started_at: str, boards: list[str], result: dict) -> None:
        conn.execute("INSERT INTO fetch_runs (started_at, finished_at, boards, result) VALUES (?, ?, ?, ?)",
                     (started_at, now(), json.dumps(boards), json.dumps(result)))

    # ---- reading (web server) ----

    def _read(self) -> sqlite3.Connection | None:
        if not self.path.is_file():
            return None
        return sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)

    def load(self, source_id: str = "S1") -> list[dict]:
        """All stored postings for a source, in a stable order (board, then posting ID)."""
        conn = self._read()
        if conn is None:
            return []
        with closing(conn):
            try:
                rows = conn.execute(f"SELECT {', '.join(FIELDS)} FROM postings WHERE source_id = ? "
                                    "ORDER BY board, CAST(posting_id AS INTEGER), posting_id",
                                    (source_id,)).fetchall()
            except sqlite3.OperationalError:   # file exists but has no tables yet
                return []
        return [dict(zip(FIELDS, row)) for row in rows]

    def summary(self) -> dict:
        """Counts and the last fetch, for /health and /api/status. Cheap enough to call per request."""
        conn = self._read()
        empty = {"postings": 0, "boards": 0, "last_fetch": None, "run": 0}
        if conn is None:
            return empty
        with closing(conn):
            try:
                count, boards = conn.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT board) FROM postings WHERE source_id = 'S1'").fetchone()
                run = conn.execute("SELECT id, finished_at FROM fetch_runs ORDER BY id DESC LIMIT 1").fetchone()
            except sqlite3.OperationalError:
                return empty
        return {"postings": count, "boards": boards,
                "last_fetch": run[1] if run else None, "run": run[0] if run else 0}
