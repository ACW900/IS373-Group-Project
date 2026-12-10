#!/usr/bin/env python3
"""Coverage (AI job finder): foundation server.

Run `python3 app.py` and open http://localhost:8000

Foundation (issue #1): imports every .md/.txt file in the sources folder, splits
them into traceable passages with the glass-box engine, and offers a side-by-side
keyword (BM25) vs. TF-IDF passage search.

Report (issue #8): POST /api/report ranks postings for a target role and compares
them with a resume (skill coverage and gaps, each quoted from a posting).

Fetch (issue #5): `python3 app.py fetch [board ...]` pulls current postings from the
Greenhouse Job Board API into SQLite (admin only: no web route fetches). The page's
report runs only on those real postings. The SYNTHETIC fixtures P1-P5 (#7) are never
shown on the page; the API serves them only when a request asks ("data": "synthetic"),
so the eval cases E1-E6 stay repeatable.
Harness (issue #6): every report is one harness run (fetch → search → compare → report)
inside guardrails, with a run log the page shows. `python3 app.py run "<role>" [resume.txt]
[--live]` runs it from the CLI; only there can it re-fetch live postings.

Standard library only: no pip install needed. No Gemini calls are made yet.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from glassbox.bm25 import BM25
from glassbox.chunking import Chunk, Document, chunk_documents, load_documents
from glassbox.config import DATA, ROOT, get_settings
from glassbox.vectors import TfidfEmbedder, rank_by_similarity
from glassbox.gemini import Gemini
from harness import FixedPlan, Harness, Limits
from posting_store import PostingStore
from postings import load_fixture_postings, load_fixture_resume
from report import MAX_RESUME_CHARS, MAX_ROLE_CHARS, Postings

STATIC = ROOT / "static"
SOURCES = Path(os.environ.get("SOURCES_DIR", DATA / "sources"))
HOST = os.environ.get("HOST", "127.0.0.1")   # the container sets 0.0.0.0; locally stay on loopback
RELEASE = {"commit": os.environ.get("COMMIT_SHA", "local"), "built_at": os.environ.get("BUILT_AT", "unavailable")}
MAX_QUERY_CHARS = 500
MAX_BODY_BYTES = 64 * 1024   # role + resume as JSON; anything bigger is refused
settings = get_settings()


class ModelBudget:
    """Caps Gemini calls from the public page so visitors can't use up the free quota: at most
    `per_minute` calls in any 60 seconds and `per_day` per UTC day. Over the cap, the report is
    shown without the AI summary and the run log says why."""

    def __init__(self, per_minute: int = 8, per_day: int = 300):
        self.per_minute, self.per_day = per_minute, per_day
        self.recent: list[float] = []
        self.day, self.today_count = "", 0
        self.lock = threading.Lock()

    def take(self) -> bool:
        import time
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        with self.lock:
            self.recent = [t for t in self.recent if now - t < 60]
            if day != self.day:
                self.day, self.today_count = day, 0
            if len(self.recent) >= self.per_minute or self.today_count >= self.per_day:
                return False
            self.recent.append(now)
            self.today_count += 1
            return True


BUDGET = ModelBudget(int(os.environ.get("SUMMARY_PER_MINUTE", "8")), int(os.environ.get("SUMMARY_PER_DAY", "300")))


def make_harness(postings: Postings, label: str) -> tuple[Harness, bool]:
    """A web harness: stored postings only, plus the Gemini summary step when a key is set and the
    budget allows one more call."""
    if settings.has_key and BUDGET.take():
        client = Gemini(settings)
        generate = lambda system, user: client.generate_text(system, user, max_tokens=600, json_mode=False)  # noqa: E731
        return Harness(postings, Limits(max_model_calls=1), data_label=label, generate=generate,
                       model_name=settings.chat_model), True
    harness = Harness(postings, data_label=label)
    harness.no_model_reason = "AI summary paused: too many requests right now, try again in a minute"
    return harness, settings.has_key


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
                      "skill coverage", "gap report", "job posting fetch (Greenhouse, admin only)",
                      "harness + run log (fixed plan, guardrails, claim check)",
                      "AI summary from retrieved quotes (Gemini, citation-checked; on when a key is set)"],
            "planned": ["meaning-based (vector) ranking", "model-chosen tool calls"],
            "postings": postings_status(),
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


class LiveData:
    """Live S1 postings from the fetch store, rebuilt when a new fetch run finishes.

    Building the index over a few hundred postings takes a few seconds, so a rebuild runs
    in a background thread and requests keep using the previous postings until it's done.
    """

    def __init__(self, store: PostingStore):
        self.store = store
        self.postings: Postings | None = None
        self.summary = {"postings": 0, "boards": 0, "last_fetch": None, "run": 0}
        self.lock = threading.Lock()

    def refresh(self, block: bool = True) -> None:
        latest = self.store.summary()
        if latest["run"] == self.summary["run"] and (self.postings or not latest["postings"]):
            return
        if not self.lock.acquire(blocking=block):
            return                      # another thread is already rebuilding
        try:
            # Greenhouse job IDs are global, so a clash between boards shouldn't happen; if it
            # ever does, keep the first posting rather than fail to build the index.
            rows, seen = [], set()
            for row in self.store.load():
                if row["posting_id"] not in seen:
                    seen.add(row["posting_id"])
                    rows.append(row)
            self.postings = Postings(rows) if rows else None
            self.summary = latest
        finally:
            self.lock.release()

    def refresh_in_background(self) -> None:
        if self.store.summary()["run"] != self.summary["run"] and not self.lock.locked():
            threading.Thread(target=self.refresh, kwargs={"block": False}, daemon=True).start()


INDEX = Index()
POSTINGS: Postings | None = None   # the SYNTHETIC fixtures P1-P5, for eval reruns only (never the page default)
LIVE: LiveData | None = None       # fetched Greenhouse postings; None in tests unless a test sets it
SYNTHETIC_LABEL = "SYNTHETIC postings P1-P5 (test data, not real jobs)"


def postings_status() -> dict:
    live = LIVE.summary if LIVE and LIVE.postings else None
    return {"live": live["postings"] if live else 0, "boards": live["boards"] if live else 0,
            "last_fetch": live["last_fetch"] if live else None,
            "synthetic": len(POSTINGS.by_id) if POSTINGS else 0,
            "default": "live" if live else "none"}


NO_POSTINGS = ("No job postings have been fetched yet, so there is nothing to search. "
               "An admin fetches them with `python3 app.py fetch`.")


def pick_postings(wanted: str) -> tuple[Postings, str, str] | None:
    """Real postings, or None if none have been fetched. Never falls back to the SYNTHETIC
    fixtures: those are served only when the request asks for them (eval reruns)."""
    if wanted == "synthetic":
        return POSTINGS, "synthetic", SYNTHETIC_LABEL
    if LIVE and LIVE.postings:
        s = LIVE.summary
        return LIVE.postings, "live", (f"Live Greenhouse postings: {s['postings']} tech roles from "
                                       f"{s['boards']} company boards, fetched {str(s['last_fetch'])[:10]}")
    return None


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
            if LIVE:
                LIVE.refresh_in_background()
            return self._json({"status": "ok", **RELEASE, "has_key": settings.has_key,
                               "sources": len(INDEX.documents), "passages": len(INDEX.passages),
                               "postings": postings_status()})
        if url.path == "/api/status":
            if LIVE:
                LIVE.refresh_in_background()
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
        """POST /api/report {"role", "resume", "data"?}. The resume is used for this answer only:
        it is never stored, and request bodies are never logged. "data" is "live" (the default:
        real fetched postings) or "synthetic" (the P1-P5 fixtures, only for eval reruns)."""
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
            role, resume, wanted = body.get("role", ""), body.get("resume", ""), body.get("data", "live")
            if not isinstance(role, str) or not isinstance(resume, str) or wanted not in ("live", "synthetic"):
                raise ValueError
        except (ValueError, AttributeError, UnicodeDecodeError):
            return self._json({"error": "expected JSON with text fields \"role\" and \"resume\""}, 400)
        if not role.strip():
            return self._json({"error": "enter a target role"}, 400)
        if len(role) > MAX_ROLE_CHARS or len(resume) > MAX_RESUME_CHARS:
            return self._json({"error": f"role is limited to {MAX_ROLE_CHARS} characters and resume to {MAX_RESUME_CHARS}"}, 413)
        if LIVE:
            LIVE.refresh_in_background()
        picked = pick_postings(wanted)
        if picked is None:
            return self._json({"error": NO_POSTINGS}, 503)
        postings, kind, label = picked
        harness, wanted_summary = make_harness(postings, label)    # stored postings only: no network fetch
        run = harness.run(role, resume, FixedPlan(role, summarize=wanted_summary))
        trace = {k: run[k] for k in ("log", "model_calls", "tool_calls", "stopped", "dropped")}
        if run["stopped"]:
            return self._json({"error": f"The run stopped: {run['stopped']}", "run": trace}, 500)
        return self._json({**run["report"], "data": label, "data_kind": kind, "run": trace})


def serve(port: int = settings.port, host: str = HOST) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def fetch_command(boards: list[str]) -> int:
    """`python3 app.py fetch [board ...]`: the only way postings get fetched (admin only)."""
    from fetch import fetch   # imported here so the web server never loads the HTTP client
    store = PostingStore()
    print(f"Fetching Greenhouse boards into {store.path} (at most 1 request a second)")
    result = fetch(boards or None, store=store)
    print(json.dumps({k: v for k, v in result.items() if k != "boards"}, indent=2))
    return 1 if result["errors"] else 0


def run_command(args: list[str]) -> int:
    """`python3 app.py run "<role>" [resume.txt] [--live] [--synthetic]`: one harness run, log printed.
    --live re-fetches every board first (admin, network); --synthetic uses P1-P5."""
    from fetch import fetch   # admin path only
    flags = {a for a in args if a.startswith("--")}
    rest = [a for a in args if not a.startswith("--")]
    if not rest or flags - {"--live", "--synthetic"}:
        print('usage: python3 app.py run "<role>" [resume.txt] [--live] [--synthetic]')
        return 2
    role = rest[0]
    resume = Path(rest[1]).read_text(encoding="utf-8") if len(rest) > 1 else load_fixture_resume()
    store = PostingStore()
    if "--synthetic" in flags:
        postings, label = Postings(load_fixture_postings()), SYNTHETIC_LABEL
    else:
        rows = store.load()
        postings, label = (Postings(rows) if rows else None), "stored Greenhouse postings"
    if postings is None and "--live" not in flags:
        print(NO_POSTINGS)
        return 1
    live = None
    if "--live" in flags:
        live = lambda boards, hosts, base: fetch(boards, store=store, allowed_hosts=hosts, base_url=base)  # noqa: E731
    generate = None
    if settings.has_key:
        client = Gemini(settings)
        generate = lambda system, user: client.generate_text(system, user, max_tokens=600, json_mode=False)  # noqa: E731
    harness = Harness(postings or Postings([]), Limits(max_model_calls=1 if generate else 0), live_fetch=live,
                      reload=lambda: Postings(store.load()), data_label=label, generate=generate,
                      model_name=settings.chat_model)
    run = harness.run(role, resume, FixedPlan(role, fetch_mode="live" if "--live" in flags else "stored",
                                              summarize=generate is not None))
    for e in run["log"]:
        print(f"  {e['step']}. {e['tool']:8} {e['status']:8} {e['ms']:7.1f} ms  in={e['input']}  out={e['output_summary']}"
              f"  sources={len(e['sources'])}")
    print(json.dumps({k: run[k] for k in ("model_calls", "tool_calls", "stopped", "dropped")}))
    if run["report"] and run["report"]["coverage"]:
        print("score:", run["report"]["coverage"]["score"])
    for sentence in (run["report"] or {}).get("summary", {}).get("sentences", []):
        print("summary:", sentence["text"], sentence["citations"])
    return 1 if run["stopped"] else 0


def main(argv: list[str] | None = None) -> int:
    global INDEX, POSTINGS, LIVE
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["fetch"]:
        return fetch_command(argv[1:])
    if argv[:1] == ["run"]:
        return run_command(argv[1:])
    if argv:
        print("usage: python3 app.py            start the web server\n"
              "       python3 app.py fetch [board ...]   fetch postings from Greenhouse (admin)\n"
              '       python3 app.py run "<role>" [resume.txt] [--live] [--synthetic]   one harness run (admin)')
        return 2
    INDEX = build_index(SOURCES)
    POSTINGS = Postings(load_fixture_postings())
    LIVE = LiveData(PostingStore())
    LIVE.refresh()
    print(f"Imported {len(INDEX.documents)} sources → {len(INDEX.passages)} passages from {SOURCES}")
    print(f"Loaded {LIVE.summary['postings']} live postings from {LIVE.store.path}"
          + ("" if LIVE.postings else "  (none yet: run `python3 app.py fetch`)"))
    server = serve()
    print(f"\n  Coverage running →  http://localhost:{settings.port}\n  (Ctrl+C to stop)\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
