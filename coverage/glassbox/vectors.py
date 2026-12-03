"""Stage 2 — REPRESENT. Vector math with plain Python (no numpy needed).

* cosine similarity: how closely two vectors point the same way (1 = same, 0 = unrelated)
* TF-IDF vectors: an offline, model-free way to turn text into vectors (backup mode)
* PCA: squashes 768-dimensional vectors down to 2 so we can draw a map
"""
from __future__ import annotations

import math
from operator import mul

from .bm25 import tokenize

Vector = list[float]


def dot(a: Vector, b: Vector) -> float:
    return sum(map(mul, a, b))


def normalize(v: Vector) -> Vector:
    length = math.sqrt(dot(v, v))
    return [x / length for x in v] if length else list(v)


def cosine(a: Vector, b: Vector) -> float:
    """Assumes both vectors are already normalized (length 1), so cosine = dot product."""
    return dot(a, b)


def rank_by_similarity(query: Vector, vectors: list[Vector], k: int) -> list[dict]:
    scored = [{"index": i, "score": cosine(query, v)} for i, v in enumerate(vectors)]
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:k]


# ---------- Offline backup: TF-IDF vectors ----------

class TfidfEmbedder:
    """Each dimension = one vocabulary word; value = how important that word is to the chunk.

    It is "vector search", but the vectors only capture word overlap, not meaning.
    Comparing it with Gemini embeddings shows what a trained model adds.
    """

    def __init__(self, texts: list[str], max_terms: int = 1500):
        docs = [set(tokenize(t)) for t in texts]
        df: dict[str, int] = {}
        for d in docs:
            for term in d:
                df[term] = df.get(term, 0) + 1
        # keep words that appear in at least 2 chunks (skip one-off noise), most common first
        common = sorted((t for t, f in df.items() if f >= 2 or len(texts) < 30),
                        key=lambda t: -df[t])[:max_terms]
        self.vocab = {t: i for i, t in enumerate(common)}
        n = len(texts)
        self.idf = [math.log((1 + n) / (1 + df[t])) + 1 for t in common]
        self.dim = len(common)

    def embed(self, text: str) -> Vector:
        v = [0.0] * self.dim
        for term in tokenize(text):
            i = self.vocab.get(term)
            if i is not None:
                v[i] += 1.0
        v = [math.log1p(x) * self.idf[i] if x else 0.0 for i, x in enumerate(v)]
        return normalize(v)


# ---------- PCA: draw high-dimensional vectors on a 2D map ----------

class Projection:
    """Principal component analysis via the small n×n Gram matrix.

    We have a few hundred chunks but 768 dimensions, so it is cheaper to work
    with chunk-to-chunk dot products (n×n) than the 768×768 covariance matrix.
    """

    def __init__(self, vectors: list[Vector], components: int = 2, iterations: int = 80):
        n, d = len(vectors), len(vectors[0])
        self.mean = [sum(col) / n for col in zip(*vectors)]
        centered = [[x - m for x, m in zip(v, self.mean)] for v in vectors]
        gram = [[0.0] * n for _ in range(n)]
        for i in range(n):
            for j in range(i, n):
                gram[i][j] = gram[j][i] = dot(centered[i], centered[j])
        self.axes: list[Vector] = []
        for c in range(components):
            u = [1.0 + 0.01 * ((i * 7919 + c * 104729) % 97) for i in range(n)]  # deterministic start
            eig = 0.0
            for _ in range(iterations):           # power iteration finds the biggest direction
                w = [dot(row, u) for row in gram]
                eig = math.sqrt(dot(w, w))
                if not eig:
                    break
                u = [x / eig for x in w]
            if not eig:
                self.axes.append([0.0] * d)
                continue
            # turn the sample-space direction back into a direction in vector space
            axis = [0.0] * d
            for weight, row in zip(u, centered):
                if weight:
                    axis = [a + weight * x for a, x in zip(axis, row)]
            self.axes.append(normalize(axis))
            # deflate: remove this direction so the next round finds the second-biggest
            gram = [[gram[i][j] - eig * u[i] * u[j] for j in range(n)] for i in range(n)]
        self.points = [self.project(v) for v in vectors]

    def project(self, v: Vector) -> list[float]:
        centered = [x - m for x, m in zip(v, self.mean)]
        return [round(dot(centered, axis), 5) for axis in self.axes]
