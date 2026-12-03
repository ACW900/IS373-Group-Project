"""Postings in the shared shape (AGENTS.md) and their passages; synthetic fixtures (issue #7).

A posting is a plain dict:
    {"source_id", "board", "posting_id", "company", "title", "location",
     "url", "fetched_at", "content_hash", "text"}
Its passages are glassbox chunks with IDs like "syn-fixtures-p1#2", built with the
same chunking settings app.py uses, so fetched postings (#5) and fixtures look the same.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from glassbox.chunking import FRONTMATTER, Chunk, Document, chunk_documents, clean_markdown

FIXTURES = Path(__file__).resolve().parent / "data" / "fixtures"
CHUNK_STRATEGY, CHUNK_SIZE, CHUNK_OVERLAP = "paragraph", 120, 0   # same as app.py


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def doc_id(posting: dict) -> str:
    """'<source_id lowercased>-<board>-<posting_id>', the part of a passage ID before '#'."""
    return f"{posting['source_id'].lower()}-{posting['board']}-{posting['posting_id']}"


def passages(postings: list[dict]) -> list[Chunk]:
    docs = [Document(id=doc_id(p), title=p["title"], filename=doc_id(p), text=p["text"])
            for p in postings]
    return chunk_documents(docs, CHUNK_STRATEGY, CHUNK_SIZE, CHUNK_OVERLAP)


def read_fixture(path: Path) -> tuple[dict[str, str], str]:
    """Split a fixture file into its front matter fields and its body text."""
    raw = Path(path).read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    match = FRONTMATTER.match(raw)
    if match:
        for line in match.group(1).splitlines():
            key, sep, value = line.partition(":")
            if sep:
                meta[key.strip()] = value.strip()
    text, _ = clean_markdown(raw)
    return meta, text


def load_fixture_postings(folder: Path = FIXTURES) -> list[dict]:
    """Synthetic postings p1.md..p5.md as posting dicts (source SYN, board 'fixtures')."""
    postings = []
    for path in sorted(Path(folder).glob("p*.md")):
        meta, text = read_fixture(path)
        if "SYNTHETIC" not in meta.get("label", ""):
            raise ValueError(f"{path.name}: fixture is missing its SYNTHETIC label")
        postings.append({
            "source_id": "SYN", "board": "fixtures", "posting_id": path.stem,
            "company": meta["company"], "title": meta["title"], "location": meta["location"],
            "url": None,   # synthetic: there is no original posting to link to
            "fetched_at": meta["fetched_at"],
            "content_hash": content_hash(text), "text": text,
        })
    return postings


def load_fixture_resume(folder: Path = FIXTURES) -> str:
    """Body text of synthetic resume R1."""
    meta, text = read_fixture(Path(folder) / "resume-r1.md")
    if "SYNTHETIC" not in meta.get("label", ""):
        raise ValueError("resume-r1.md: fixture is missing its SYNTHETIC label")
    return text
