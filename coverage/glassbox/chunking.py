"""Stage 1 — IMPORT and CHUNK.

Documents are split into small, traceable pieces ("chunks"). Every chunk keeps
an ID like `chunking#4` = 4th chunk of chunking.md, so any answer can point
back to the exact passage it came from.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass
class Document:
    id: str          # file stem, e.g. "chunking"
    title: str
    filename: str
    text: str


@dataclass
class Chunk:
    id: str          # e.g. "chunking#4"
    doc_id: str
    title: str
    ordinal: int
    text: str
    words: int
    overlap_words: int = 0   # how many leading words were copied from the previous chunk

    def to_dict(self) -> dict:
        return asdict(self)


FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def clean_markdown(text: str) -> tuple[str, str | None]:
    """Remove YAML front matter and link URLs (they waste tokens and add noise)."""
    title = None
    match = FRONTMATTER.match(text)
    if match:
        for line in match.group(1).splitlines():
            if line.startswith("title:"):
                title = line.split(":", 1)[1].strip()
        text = text[match.end():]
    text = MD_LINK.sub(r"\1", text)
    text = re.sub(r"^:::.*$", "", text, flags=re.M)          # VitePress tip blocks
    return text.strip(), title


def load_documents(folder: Path) -> list[Document]:
    docs = []
    for path in sorted(list(folder.glob("*.md")) + list(folder.glob("*.txt"))):
        text, title = clean_markdown(path.read_text(encoding="utf-8"))
        if not text:
            continue
        heading = re.search(r"^#\s+(.+)$", text, re.M)
        title = (heading.group(1) if heading else None) or title or path.stem
        docs.append(Document(id=path.stem, title=title.strip(), filename=path.name, text=text))
    return docs


def paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _words(text: str) -> list[str]:
    return text.split()


def chunk_paragraphs(doc: Document, max_words: int, overlap: int) -> list[Chunk]:
    """Keep paragraphs whole; glue short ones together until max_words.

    A paragraph longer than max_words is cut into word windows.
    `overlap` repeats the last N words of the previous chunk at the start of
    the next one, so a fact split across a boundary still appears whole.
    """
    pieces: list[str] = []
    buffer: list[str] = []
    for para in paragraphs(doc.text):
        para_words = _words(para)
        if len(para_words) > max_words:                       # too long: window it
            if buffer:
                pieces.append(" ".join(buffer)); buffer = []
            for start in range(0, len(para_words), max_words):
                pieces.append(" ".join(para_words[start:start + max_words]))
            continue
        if buffer and len(buffer) + len(para_words) > max_words:
            pieces.append(" ".join(buffer)); buffer = []
        # keep a line break between glued paragraphs for readability
        buffer.extend((["\n\n"] if buffer else []) + para_words)
    if buffer:
        pieces.append(" ".join(buffer))
    pieces = [p.replace(" \n\n ", "\n\n") for p in pieces]
    return _with_overlap(doc, pieces, overlap)


def chunk_fixed(doc: Document, size: int, overlap: int) -> list[Chunk]:
    """Ignore structure entirely: every `size` words is a chunk."""
    words = _words(doc.text)
    pieces = [" ".join(words[i:i + size]) for i in range(0, len(words), size)]
    return _with_overlap(doc, pieces, overlap)


def _with_overlap(doc: Document, pieces: list[str], overlap: int) -> list[Chunk]:
    chunks = []
    previous_tail: list[str] = []
    for n, piece in enumerate(pieces, 1):
        lead = previous_tail[-overlap:] if overlap and previous_tail else []
        text = (" ".join(lead) + " … " + piece) if lead else piece
        chunks.append(Chunk(id=f"{doc.id}#{n}", doc_id=doc.id, title=doc.title,
                            ordinal=n, text=text, words=len(_words(text)),
                            overlap_words=len(lead)))
        previous_tail = _words(piece)
    return chunks


def chunk_documents(docs: list[Document], strategy: str = "paragraph",
                    size: int = 120, overlap: int = 0) -> list[Chunk]:
    size = max(20, min(int(size), 600))
    overlap = max(0, min(int(overlap), size // 2))
    splitter = chunk_fixed if strategy == "fixed" else chunk_paragraphs
    out: list[Chunk] = []
    for doc in docs:
        out.extend(splitter(doc, size, overlap))
    return out
