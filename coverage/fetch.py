"""Issue #5: the fetch tool. Greenhouse Job Board API → clean → filter → dedupe → store.

    fetch(boards) -> {"added", "updated", "removed", "errors", ...}     (AGENTS.md contract)

Rules this module follows (AGENTS.md, "Data and security"):
- Only the public GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true,
  and only hosts on the allowlist. No key, no login.
- At most one request a second, with a generic User-Agent.
- Admin only: run from the CLI (`python3 app.py fetch`). No web route calls it.
- Posting text is untrusted data. HTML is stripped to plain text, and nothing in a
  posting is ever followed, executed or treated as an instruction.
- A board whose fetch fails keeps its stored postings. Only a successful fetch can
  add, update or remove postings for that board.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlparse

from posting_store import PostingStore, now

SOURCE_ID = "S1"
BOARDS_FILE = Path(__file__).resolve().parent / "data" / "boards.json"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/"
ALLOWED_HOSTS = frozenset({"boards-api.greenhouse.io"})
USER_AGENT = "coverage-fetch/0.1 (student project; public job board API)"
MIN_INTERVAL = 1.0                 # seconds between requests: at most 1 a second
TIMEOUT = 30
MAX_BYTES = 25 * 1024 * 1024       # the biggest board we checked (Stripe) is about 9 MB
BOARD_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


# ---- HTML → plain text ----

BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
         "tr", "table", "section", "article", "blockquote", "hr"}


class _Text(HTMLParser):
    """Collect text; block tags become line breaks, list items become "- " lines."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0          # inside <script>/<style>
        self.in_li = 0         # inside a list item: blocks there break the line, not the paragraph
        self.bullet = False    # a "- " is owed before the next text

    def _break(self, tag: str) -> None:
        self.out.append("\n" if tag == "br" or self.in_li else "\n\n")

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "li":
            self.out.append("\n")
            self.in_li += 1
            self.bullet = True
        elif tag in BLOCK:
            self._break(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "li":
            self.in_li = max(0, self.in_li - 1)
            self.bullet = False
            self.out.append("\n")
        elif tag in BLOCK:
            self._break(tag)

    def handle_data(self, data):
        if self.skip:
            return
        if self.bullet and data.strip():
            self.out.append("- ")
            self.bullet = False
            data = data.lstrip()
        self.out.append(data)


def html_to_text(content: str) -> str:
    """Greenhouse sends the description as escaped HTML ("&lt;p&gt;..."): unescape, then strip tags.
    Paragraphs become blank-line-separated blocks, so glassbox's paragraph chunking keeps them whole."""
    parser = _Text()
    parser.feed(html.unescape(content or ""))
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ")
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"(?<=\n)(- [^\n]*)\n\n+(?=- )", r"\1\n", text)   # one list, no blank lines inside
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---- board list and title filter ----

def load_boards(path: Path = BOARDS_FILE) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    for b in config["boards"]:
        if not BOARD_TOKEN.match(b["board"]):
            raise ValueError(f"bad board token in {Path(path).name}: {b['board']!r}")
    return config


def _word(term: str) -> re.Pattern:
    """Whole-word match; all-caps terms like "IT" or "QA" match case-sensitively, so "it" doesn't count."""
    flags = 0 if term.isupper() else re.IGNORECASE
    return re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", flags)


class TitleFilter:
    def __init__(self, include: list[str], exclude: list[str]):
        self.include = [_word(t) for t in include]
        self.exclude = [_word(t) for t in exclude]

    def keep(self, title: str) -> bool:
        if self.include and not any(p.search(title) for p in self.include):
            return False
        return not any(p.search(title) for p in self.exclude)


# ---- HTTP with an allowlist and a rate limit ----

class Throttle:
    """Wait so two requests are never less than `interval` seconds apart."""

    def __init__(self, interval: float = MIN_INTERVAL, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self.last: float | None = None

    def wait(self) -> None:
        if self.last is not None:
            gap = self.clock() - self.last
            if gap < self.interval:
                self.sleep(self.interval - gap)
        self.last = self.clock()


class FetchError(Exception):
    pass


def get_json(url: str, allowed_hosts=ALLOWED_HOSTS, throttle: Throttle | None = None) -> dict:
    parts = urlparse(url)
    if parts.scheme not in ("https", "http") or parts.hostname not in allowed_hosts:
        raise FetchError(f"host not on the allowlist: {parts.hostname}")
    if parts.scheme == "http" and parts.hostname not in ("127.0.0.1", "localhost"):
        raise FetchError("plain http is only allowed for the local test server")
    if throttle:
        throttle.wait()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            # urlopen follows redirects; refuse to read anything that ended up off the allowlist.
            if urlparse(resp.geturl()).hostname not in allowed_hosts:
                raise FetchError("redirected off the allowlist")
            body = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FetchError(f"network error: {getattr(e, 'reason', e)}") from None
    if len(body) > MAX_BYTES:
        raise FetchError("response too large")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise FetchError("response was not JSON") from None


# ---- one board → postings in the shared shape ----

def _location(job: dict) -> str:
    loc = job.get("location") or {}
    return str(loc.get("name") or "").strip() or "not stated"


def to_posting(job: dict, board: str, company: str, fetched_at: str) -> dict | None:
    """A Greenhouse job as a posting dict (AGENTS.md shape), or None if it can't be cited safely."""
    url = str(job.get("absolute_url") or "")
    try:
        posting_id = str(int(job.get("id")))
    except (TypeError, ValueError):
        return None
    if urlparse(url).scheme not in ("https", "http"):
        return None   # every S1 claim must link to a real http(s) posting
    text = html_to_text(str(job.get("content") or ""))
    if not text:
        return None
    return {"source_id": SOURCE_ID, "board": board, "posting_id": posting_id,
            "company": company, "title": str(job.get("title") or "").strip(),
            "location": _location(job), "url": url, "fetched_at": fetched_at,
            "content_hash": content_hash(text), "text": text}


def dedupe(postings: list[dict]) -> tuple[list[dict], int]:
    """Merge copies of one job listed under several IDs (same title and same text, usually one per
    city). Keeps the lowest ID and joins the locations. Without this, one job copied to three
    cities would count as three postings asking for each skill."""
    by_key: dict[tuple[str, str], dict] = {}
    merged = 0
    for p in sorted(postings, key=lambda p: int(p["posting_id"])):
        key = (p["title"].lower(), p["content_hash"])
        first = by_key.get(key)
        if first is None:
            by_key[key] = dict(p)
            continue
        merged += 1
        places = first["location"].split("; ")
        if p["location"] not in places:
            first["location"] = "; ".join(places + [p["location"]])
    return list(by_key.values()), merged


def fetch_board(board: str, company: str, title_filter: TitleFilter, fetched_at: str,
                base_url: str = GREENHOUSE, allowed_hosts=ALLOWED_HOSTS,
                throttle: Throttle | None = None) -> dict:
    """Fetch and clean one board. Raises FetchError when the answer can't be trusted."""
    if not BOARD_TOKEN.match(board):
        raise FetchError("bad board token")
    data = get_json(f"{base_url}{quote(board)}/jobs?content=true", allowed_hosts, throttle)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        raise FetchError("unexpected response shape (no jobs list)")
    if not jobs:
        # An empty board is more often a glitch than a company with zero openings.
        # Keep what we have; a person can clear the board by hand if it really closed.
        raise FetchError("board returned no jobs; kept the stored postings")
    kept = [j for j in jobs if title_filter.keep(str(j.get("title") or ""))]
    postings = [p for p in (to_posting(j, board, company, fetched_at) for j in kept) if p]
    postings, merged = dedupe(postings)
    return {"postings": postings, "listed": len(jobs), "kept": len(kept),
            "skipped": len(kept) - len(postings) - merged, "merged": merged}


# ---- the tool ----

def fetch(boards: list[str] | None = None, *, config: dict | None = None,
          store: PostingStore | None = None, base_url: str = GREENHOUSE,
          allowed_hosts=ALLOWED_HOSTS, throttle: Throttle | None = None,
          today: str | None = None, log=print) -> dict:
    """Fetch the given boards (default: every board in boards.json) and update the store.

    Returns the AGENTS.md contract {"added", "updated", "removed", "errors"} plus
    "boards" (per-board detail) and "postings" (how many S1 postings are stored now).
    """
    config = config or load_boards()
    names = {b["board"]: b["company"] for b in config["boards"]}
    boards = list(dict.fromkeys(boards or names))
    title_filter = TitleFilter(config.get("include_title", []), config.get("exclude_title", []))
    store = store or PostingStore()
    throttle = throttle or Throttle()
    fetched_at = today or date.today().isoformat()
    started = now()
    result = {"added": 0, "updated": 0, "removed": 0, "errors": [], "boards": {}}
    with closing(store.connect()) as conn:
        for board in boards:
            if board not in names:
                result["errors"].append(f"{board}: not in boards.json")
                continue
            try:
                got = fetch_board(board, names[board], title_filter, fetched_at,
                                  base_url, allowed_hosts, throttle)
            except FetchError as e:
                result["errors"].append(f"{board}: {e}")
                log(f"  {board:16} FAILED  {e} (stored postings kept)")
                continue
            changes = store.replace_board(conn, SOURCE_ID, board, got["postings"])
            conn.commit()   # one board at a time, so a later failure can't undo this one
            for k in ("added", "updated", "removed"):
                result[k] += changes[k]
            detail = {**changes, "stored": len(got["postings"]),
                      **{k: got[k] for k in ("listed", "kept", "merged", "skipped")}}
            result["boards"][board] = detail
            log(f"  {board:16} listed {got['listed']:4}  kept {got['kept']:4}  stored {len(got['postings']):4}"
                f"  (+{changes['added']} ~{changes['updated']} -{changes['removed']}, merged {got['merged']})")
        result["postings"] = conn.execute(
            "SELECT COUNT(*) FROM postings WHERE source_id = ?", (SOURCE_ID,)).fetchone()[0]
        store.log_run(conn, started, boards, {k: v for k, v in result.items() if k != "boards"})
        conn.commit()
    return result
