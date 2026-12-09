"""Issue #8: the search, compare and report tools over postings (AGENTS.md contracts).

    search(role, k)               -> {"postings": [...]}            rank postings for a target role
    compare(resume, posting_ids)  -> {"covered", "gaps", "score"}   skills asked vs. skills shown
    report(role, resume, k)       -> everything the page shows

Rules this module follows (AGENTS.md):
- A skill is "asked" when at least 2 of the matching postings mention it.
- Every covered skill and gap names its postings, with a passage ID and a quote cut
  verbatim from that passage. Nothing is claimed without a quote.
- Pay is quoted from the posting or reported as "not stated in the posting" (eval E5).
- Posting text is only ever searched for skill words; it can't change what the code
  does (eval E6).
- Nothing here stores or logs the resume.
"""
from __future__ import annotations

import re

from glassbox.bm25 import BM25, tokenize
from glassbox.chunking import Chunk
from postings import doc_id, passages
from skills import find_skills, load_skills, term_pattern

MIN_POSTINGS = 2            # "asked" = mentioned by at least this many matching postings
TITLE_WEIGHT = 3            # search(): a title match counts this many times a match anywhere else
MAX_ROLE_CHARS = 200
MAX_RESUME_CHARS = 20000
QUOTE_CHARS = 160           # longest quote shown on the page
NOT_STATED = "not stated in the posting"
PAY = re.compile(r"\$\s?\d")
SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n")


def quote_around(text: str, start: int, end: int, limit: int = QUOTE_CHARS) -> str:
    """The sentence (or line) holding text[start:end], cut verbatim and kept under `limit`."""
    ends = [m.end() for m in SENTENCE_END.finditer(text)]   # "." inside "$24.50" or "Node.js" is not an end
    left = max((e for e in ends if e <= start), default=0)
    right = min((e for e in ends if e >= end), default=len(text))
    left, right = _shrink(text, left, right, start, end, limit)
    return text[left:right].strip()


def _shrink(text: str, left: int, right: int, start: int, end: int, limit: int) -> tuple[int, int]:
    """Trim a span to `limit` characters around the match, cutting at spaces."""
    if right - left <= limit:
        return left, right
    room = max(0, limit - (end - start)) // 2
    left = max(left, start - room)
    right = min(right, end + room)
    if left > 0 and text[left - 1] != " ":
        space = text.find(" ", left, start)
        left = space + 1 if space != -1 else left
    if right < len(text) and text[right] != " ":
        space = text.rfind(" ", end, right)
        right = space if space != -1 else right
    return left, right


class Postings:
    """The postings the tools work over, with their passages and a keyword index."""

    def __init__(self, postings: list[dict], skills: list[dict] | None = None):
        self.skills = skills if skills is not None else load_skills()
        self.by_id = {p["posting_id"]: p for p in postings}
        if len(self.by_id) != len(postings):
            raise ValueError("posting_id values must be unique")
        self.passages: dict[str, list[Chunk]] = {pid: [] for pid in self.by_id}
        doc_to_pid = {doc_id(p): p["posting_id"] for p in postings}
        for chunk in passages(postings):
            self.passages[doc_to_pid[chunk.doc_id]].append(chunk)
        self.order = list(self.by_id)
        # One BM25 document per posting: title + location + body, so a role like
        # "junior data engineer" can match the title even when the body doesn't repeat it.
        self.bm25 = BM25([f"{p['title']}. {p['location']}. {p['text']}" for p in postings])
        # A second index over titles only. On the live postings (Dec 9) a rare query word
        # found only in a few job descriptions ("junior") outranked postings titled
        # "Data Engineer", so the title score counts TITLE_WEIGHT times in search().
        self.title_bm25 = BM25([p["title"] for p in postings])
        self.mentions = {pid: self._mentions(pid) for pid in self.by_id}

    def _mentions(self, pid: str) -> dict[str, dict]:
        """skill -> first {"posting_id", "passage_id", "quote", "matched"} in this posting."""
        found: dict[str, dict] = {}
        for chunk in self.passages[pid]:
            for skill, words in find_skills(chunk.text, self.skills).items():
                if skill in found:
                    continue
                entry = next(e for e in self.skills if e["skill"] == skill)
                match = min((m for t in [entry["skill"], *entry["aliases"]]
                             for m in term_pattern(t).finditer(chunk.text)), key=lambda m: m.start())
                found[skill] = {"posting_id": pid, "passage_id": chunk.id,
                                "quote": quote_around(chunk.text, match.start(), match.end()),
                                "matched": words[0]}
        return found

    # ---- tools ----

    def search(self, role: str, k: int = 5) -> dict:
        role = role.strip()[:MAX_ROLE_CHARS]
        k = max(1, min(int(k), 10))
        terms = set(tokenize(role))
        if not terms:
            return {"postings": []}
        n = len(self.order)
        full = {h["index"]: h for h in self.bm25.search(role, n)}
        title = {h["index"]: h["score"] for h in self.title_bm25.search(role, n)}
        score = {i: TITLE_WEIGHT * title.get(i, 0.0) + (full[i]["score"] if i in full else 0.0)
                 for i in set(full) | set(title)}
        out = []
        for i in sorted(score, key=lambda i: (-score[i], i))[:k]:
            pid = self.order[i]
            p = self.by_id[pid]
            hit_passages = [c.id for c in self.passages[pid] if terms & set(tokenize(c.text))]
            matched = full[i]["matched"] if i in full else sorted(terms & set(tokenize(p["title"])))
            out.append({"posting_id": pid, "company": p["company"], "title": p["title"],
                        "url": p["url"], "score": round(score[i], 4), "method": "keyword (BM25, title weighted)",
                        "matched": matched, "passage_ids": hit_passages})
        return {"postings": out}

    def compare(self, resume_text: str, posting_ids: list[str]) -> dict:
        resume_skills = set(find_skills(resume_text[:MAX_RESUME_CHARS], self.skills))
        ids = [pid for pid in dict.fromkeys(posting_ids) if pid in self.by_id]
        asked: dict[str, list[dict]] = {}
        for entry in self.skills:                         # skills.json order keeps output stable
            skill = entry["skill"]
            cites = [self.mentions[pid][skill] for pid in ids if skill in self.mentions[pid]]
            if len(cites) >= MIN_POSTINGS:
                asked[skill] = [{key: c[key] for key in ("posting_id", "passage_id", "quote")}
                                for c in cites]
        covered = [{"skill": s, "postings": c} for s, c in asked.items() if s in resume_skills]
        gaps = [{"skill": s, "postings": c} for s, c in asked.items() if s not in resume_skills]
        ratio = round(len(covered) / len(asked), 2) if asked else 0.0
        return {"covered": covered, "gaps": gaps,
                "score": {"covered": len(covered), "asked": len(asked), "ratio": ratio}}

    def pay(self, pid: str) -> dict:
        """The pay sentence quoted from the posting, or NOT_STATED (eval E5)."""
        for chunk in self.passages[pid]:
            m = PAY.search(chunk.text)
            if m:
                return {"stated": True, "passage_id": chunk.id,
                        "quote": quote_around(chunk.text, m.start(), m.end())}
        return {"stated": False, "text": NOT_STATED}

    def report(self, role: str, resume_text: str, k: int = 5) -> dict:
        found = self.search(role, k)["postings"]
        for card in found:
            p = self.by_id[card["posting_id"]]
            card.update(location=p["location"], fetched_at=p["fetched_at"],
                        source_id=p["source_id"], pay=self.pay(card["posting_id"]),
                        skills=sorted(self.mentions[card["posting_id"]]))
        resume = resume_text.strip()
        coverage = self.compare(resume, [c["posting_id"] for c in found]) if resume and found else None
        return {"role": role.strip()[:MAX_ROLE_CHARS], "postings": found, "coverage": coverage,
                "min_postings": MIN_POSTINGS}
