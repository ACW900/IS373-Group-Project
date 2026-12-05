#!/usr/bin/env python3
"""Coverage (AI job finder): foundation server.

Run `python3 app.py` and open http://localhost:8000

Foundation (issue #1): imports every .md/.txt file in the sources folder, splits
them into traceable passages with the glass-box engine, and offers a side-by-side
keyword (BM25) vs. TF-IDF passage search.

Report (issue #8): POST /api/report ranks postings for a target role and compares
them with a resume (skill coverage and gaps, each quoted from a posting). Until the
fetch tool (#5) lands, the postings are the SYNTHETIC fixtures P1-P5 (#7).
Fetching live postings and the harness loop (#6) are NOT built yet.

Standard library only: no pip install needed. No Gemini calls are made yet.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from glassbox.bm25 import BM25
from glassbox.chunking import Chunk, Document, chunk_documents, load_documents
from glassbox.config import DATA, ROOT, get_settings
from glassbox.vectors import TfidfEmbedder, rank_by_similarity
from postings import load_fixture_postings, load_fixture_resume
from report import MAX_RESUME_CHARS, MAX_ROLE_CHARS, Postings

STATIC = ROOT / "static"
SOURCES = Path(os.environ.get("SOURCES_DIR", DATA / "sources"))
HOST = os.environ.get("HOST", "127.0.0.1")   # the container sets 0.0.0.0; locally stay on loopback
RELEASE = {"commit": os.environ.get("COMMIT_SHA", "local"), "built_at": os.environ.get("BUILT_AT", "unavailable")}
MAX_QUERY_CHARS = 500
MAX_BODY_BYTES = 64 * 1024   # role + resume as JSON; anything bigger is refused
settings = get_settings()


@dataclass
class Index:
    """Everything the server knows about the imported sources, rebuilt at start-up."""
    documents: list[Document] = field(default_factory=list)
    passages: list[Chunk] = field(default_factory=list)
    bm25: BM25 | None = None
    tfidf: TfidfEmbedder | None = None
    tfidf_vectors: list[list[float]] = field(default_factory=list)

    def status(self) -> dict:
        counts: dict[str, int] = {}
        for p in self.passages:
            counts[p.doc_id] = counts.get(p.doc_id, 0) + 1
        return {
            "sources": [{"id": d.id, "title": d.title, "file": d.filename, "passages": counts.get(d.id, 0)}
                        for d in self.documents],
            "passage_count": len(self.passages),
            "has_key": settings.has_key,
            "built": ["import", "chunking", "keyword search (BM25)", "TF-IDF vector search",
                      "skill coverage", "gap report (on SYNTHETIC postings)"],
            "planned": ["job posting fetch (Greenhouse)", "meaning-based (vector) ranking", "harness + run log"],
        }

    def search(self, query: str, k: int = 5) -> dict:
        query = query.strip()[:MAX_QUERY_CHARS]
        k = max(1, min(k, 10))
        if not query or not self.passages:
            return {"query": query, "keyword": [], "tfidf": []}

        def card(hit: dict) -> dict:
            p = self.passages[hit["index"]]
            return {"passage_id": p.id, "source_id": p.doc_id, "title": p.title,
                    "score": round(hit["score"], 4), "text": p.text}

        keyword = [card(h) | {"matched": h["matched"]} for h in self.bm25.search(query, k)]
        qv = self.tfidf.embed(query)
        tfidf = [card(h) for h in rank_by_similarity(qv, self.tfidf_vectors, k) if h["score"] > 0] if any(qv) else []
        return {"query": query, "keyword": keyword, "tfidf": tfidf}


def build_index(folder: Path) -> Index:
    """Import → clean → split into passages with stable IDs like `n01#3`."""
    docs = load_documents(folder) if folder.is_dir() else []
    passages = chunk_documents(docs, "paragraph", 120, 0)
    texts = [p.text for p in passages]
    tfidf = TfidfEmbedder(texts) if texts else None
    return Index(docs, passages, BM25(texts), tfidf, [tfidf.embed(t) for t in texts] if tfidf else [])


INDEX = Index()
POSTINGS: Postings | None = None   # built at start-up from the SYNTHETIC fixtures


class Handler(BaseHTTPRequestHandler):
    server_version = "CoverageChecker/0.1"

    def log_message(self, fmt, *args):
        if "/api/" in str(args[0] if args else ""):   # args[0] is an int when send_error logs
            sys.stderr.write("  " + (fmt % args) + "\n")

    def _send(self, body: bytes, content_type: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200):
        self._send(json.dumps(data).encode("utf-8"), "application/json", status)

    def _static(self, rel: str):
        path = (STATIC / rel).resolve()
        if STATIC.resolve() not in path.parents or not path.is_file():
            self.send_error(404)
            return
        self._send(path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/":
            return self._static("index.html")
        if url.path.startswith("/static/"):
            return self._static(url.path[len("/static/"):])
        if url.path == "/health":
            return self._json({"status": "ok", **RELEASE, "has_key": settings.has_key,
                               "sources": len(INDEX.documents), "passages": len(INDEX.passages)})
        if url.path == "/api/status":
            return self._json({**INDEX.status(), **RELEASE})
        if url.path == "/api/sample-resume":
            return self._json({"label": "SYNTHETIC resume R1 (not a real person)", "text": load_fixture_resume()})
        if url.path == "/api/search":
            try:
                k = int(q.get("k", ["5"])[0])
            except ValueError:
                k = 5
            return self._json(INDEX.search(q.get("q", [""])[0], k))
        self.send_error(404)

    def do_POST(self):
        """POST /api/report {"role", "resume"}. The resume is used for this answer only:
        it is never stored, and request bodies are never logged."""
        if urlparse(self.path).path != "/api/report":
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY_BYTES:
            return self._json({"error": "send a JSON body under 64 KB"}, 413 if length > 0 else 400)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            role, resume = body.get("role", ""), body.get("resume", "")
            if not isinstance(role, str) or not isinstance(resume, str):
                raise ValueError
        except (ValueError, AttributeError, UnicodeDecodeError):
            return self._json({"error": "expected JSON with text fields \"role\" and \"resume\""}, 400)
        if not role.strip():
            return self._json({"error": "enter a target role"}, 400)
        if len(role) > MAX_ROLE_CHARS or len(resume) > MAX_RESUME_CHARS:
            return self._json({"error": f"role is limited to {MAX_ROLE_CHARS} characters and resume to {MAX_RESUME_CHARS}"}, 413)
        return self._json({**POSTINGS.report(role, resume), "data": "SYNTHETIC postings P1-P5 (test data, not real jobs)"})


def serve(port: int = settings.port, host: str = HOST) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> int:
    global INDEX, POSTINGS
    INDEX = build_index(SOURCES)
    POSTINGS = Postings(load_fixture_postings())
    print(f"Imported {len(INDEX.documents)} sources → {len(INDEX.passages)} passages from {SOURCES}")
    print(f"Loaded {len(POSTINGS.by_id)} SYNTHETIC postings for the report")
    server = serve()
    print(f"\n  Coverage running →  http://localhost:{settings.port}\n  (Ctrl+C to stop)\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
