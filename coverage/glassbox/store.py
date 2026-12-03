"""SQLite storage: an embedding cache and a cache of answers for offline replay.

Embeddings are keyed by (model, dimension, task, SHA-256 of the text). If a
chunk's text hasn't changed, we never pay for its embedding again — even after
re-chunking, any identical chunk is a cache hit.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS embeddings (
                model TEXT, dim INTEGER, task TEXT, sha256 TEXT, vector TEXT,
                created REAL, PRIMARY KEY (model, dim, task, sha256))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS triples (
                model TEXT, sha256 TEXT, triples TEXT, created REAL, PRIMARY KEY (model, sha256))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS answers (
                key TEXT PRIMARY KEY, question TEXT, answer TEXT, prompt_tokens INTEGER,
                created REAL)""")

    # ---- embeddings ----
    def get_vectors(self, model: str, dim: int, task: str, texts: list[str]) -> dict[str, list[float]]:
        hashes = list({text_hash(t) for t in texts})
        found: dict[str, list[float]] = {}
        with self.lock:
            for i in range(0, len(hashes), 500):
                batch = hashes[i:i + 500]
                marks = ",".join("?" * len(batch))
                rows = self.db.execute(
                    f"SELECT sha256, vector FROM embeddings WHERE model=? AND dim=? AND task=?"
                    f" AND sha256 IN ({marks})", (model, dim, task, *batch)).fetchall()
                found.update({sha: json.loads(vec) for sha, vec in rows})
        return found

    def put_vectors(self, model: str, dim: int, task: str, pairs: list[tuple[str, list[float]]]) -> None:
        now = time.time()
        with self.lock, self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO embeddings VALUES (?,?,?,?,?,?)",
                [(model, dim, task, text_hash(t), json.dumps([round(x, 7) for x in v]), now)
                 for t, v in pairs])

    def count_vectors(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]

    # ---- graph facts (triples), keyed by chunk text so re-chunking reuses them ----
    def get_triples(self, model: str, texts: list[str]) -> dict[str, list[dict]]:
        hashes = list({text_hash(t) for t in texts})
        found: dict[str, list[dict]] = {}
        with self.lock:
            for i in range(0, len(hashes), 500):
                batch = hashes[i:i + 500]
                rows = self.db.execute(
                    f"SELECT sha256, triples FROM triples WHERE model=? AND sha256 IN ({','.join('?' * len(batch))})",
                    (model, *batch)).fetchall()
                found.update({sha: json.loads(t) for sha, t in rows})
        return found

    def put_triples(self, model: str, pairs: list[tuple[str, list[dict]]]) -> None:
        now = time.time()
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO triples VALUES (?,?,?,?)",
                                [(model, text_hash(t), json.dumps(tr), now) for t, tr in pairs])

    # ---- answers (offline replay) ----
    def save_answer(self, key: str, question: str, answer: str, prompt_tokens: int | None) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?)",
                            (key, question, answer, prompt_tokens, time.time()))

    def load_answer(self, key: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT answer, prompt_tokens, created FROM answers WHERE key=?",
                                  (key,)).fetchone()
        return {"answer": row[0], "prompt_tokens": row[1], "created": row[2]} if row else None
