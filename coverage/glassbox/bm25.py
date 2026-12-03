"""Keyword retrieval with BM25 — the classic search-engine baseline.

BM25 scores a chunk higher when it contains the question's words, especially
rare words, and doesn't over-reward very long chunks. It knows nothing about
meaning: "fee" and "cost" are unrelated strings to it.
"""
from __future__ import annotations

import math
import re
from collections import Counter

STOP = set("""a an and are as at be by can could do does for from had has have how
i if in into is it its may me my not of on or our should so than that the their them
then there these they this to was we were what when where which who why will with
would you your about after before also just more most only other over same such
""".split())


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_len = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0
        df = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        # Rare words get a big IDF (inverse document frequency) weight.
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}

    def search(self, query: str, k: int = 5) -> list[dict]:
        terms = list(dict.fromkeys(tokenize(query)))
        results = []
        for i, doc in enumerate(self.docs):
            score, matched = 0.0, []
            for term in terms:
                tf = doc.get(term, 0)
                if not tf:
                    continue
                norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / (self.avg_len or 1))
                score += self.idf[term] * tf * (self.k1 + 1) / (tf + norm)
                matched.append(term)
            if score > 0:
                results.append({"index": i, "score": score, "matched": matched})
        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:k]
