"""Run: python3 -m unittest discover -s tests -v   (no key or internet needed)"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import app  # noqa: E402
import fake_gemini  # noqa: E402
from glassbox.bm25 import BM25  # noqa: E402
from glassbox.chunking import Document, chunk_documents, clean_markdown  # noqa: E402
from glassbox.config import Settings  # noqa: E402
from glassbox.gemini import Gemini, GeminiError  # noqa: E402
from glassbox.store import Store  # noqa: E402
from glassbox.vectors import TfidfEmbedder, cosine, normalize  # noqa: E402

SAMPLES = HERE / "sample_sources"
DOC = Document("events", "Events", "events.txt",
               "# Events\n\nThe Events Committee organizes monthly workshops.\n\n"
               "Visitors sign in at the welcome desk.\n\nNo date has been announced for the annual meeting.")


# ---- engine tests carried over from the individual glass-box app ----

class Chunking(unittest.TestCase):
    def test_paragraph_ids_are_stable_and_traceable(self):
        a = chunk_documents([DOC], "paragraph", 20, 0)
        b = chunk_documents([DOC], "paragraph", 20, 0)
        self.assertEqual([c.id for c in a], [c.id for c in b])
        self.assertTrue(all(c.id.startswith("events#") for c in a))

    def test_small_paragraphs_are_glued_until_limit(self):
        self.assertEqual(len(chunk_documents([DOC], "paragraph", 200, 0)), 1)

    def test_frontmatter_and_links_removed(self):
        text, title = clean_markdown("---\ntitle: Hello\n---\n\nSee [the docs](https://x.y/z).")
        self.assertEqual(title, "Hello")
        self.assertEqual(text, "See the docs.")


class Retrieval(unittest.TestCase):
    def test_bm25_prefers_exact_terms(self):
        bm = BM25(["welcome desk sign in", "monthly workshops committee", "annual meeting date"])
        self.assertEqual(bm.search("who runs the workshops?")[0]["index"], 1)
        self.assertEqual(bm.search("zebra"), [])

    def test_cosine_and_normalize(self):
        self.assertAlmostEqual(cosine(normalize([1, 0]), normalize([0.8, 0.6])), 0.8)

    def test_tfidf_ranks_word_overlap(self):
        texts = ["cats purr", "dogs bark loudly", "fees cost money"]
        emb = TfidfEmbedder(texts)
        q = emb.embed("cats")
        self.assertGreater(cosine(q, emb.embed(texts[0])), cosine(q, emb.embed(texts[2])))


class StoreAndGemini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = fake_gemini.start(0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/v1beta/models/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        fake_gemini.STATE.update(fail_next_429=0, require_nested=False, calls=[])

    def test_embedding_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.sqlite")
            store.put_vectors("m", 2, "doc", [("hello", [0.6, 0.8])])
            self.assertEqual(store.get_vectors("m", 2, "doc", ["hello", "other"]), {
                __import__("glassbox.store").store.text_hash("hello"): [0.6, 0.8]})

    def test_embed_with_fake_gemini(self):
        g = Gemini(Settings("fake", "gemini-embedding-001", "c", 768, 0, self.base))
        vecs = g.embed_batch(["a", "b"], "RETRIEVAL_DOCUMENT")
        self.assertEqual((len(vecs), len(vecs[0])), (2, 768))

    def test_bad_key_is_clear_error(self):
        g = Gemini(Settings("wrong", "m", "c", 768, 0, self.base))
        with self.assertRaises(GeminiError) as ctx:
            g.embed_batch(["x"], "RETRIEVAL_QUERY")
        self.assertEqual(ctx.exception.status, 403)


# ---- the coverage checker's own foundation ----

class ImportAndSearch(unittest.TestCase):
    def test_import_gives_traceable_passages(self):
        idx = app.build_index(SAMPLES)
        self.assertEqual([d.id for d in idx.documents], ["sample"])
        self.assertGreater(len(idx.passages), 0)
        self.assertTrue(all(p.id.startswith("sample#") for p in idx.passages))

    def test_reimport_is_stable(self):
        a, b = app.build_index(SAMPLES), app.build_index(SAMPLES)
        self.assertEqual([p.id for p in a.passages], [p.id for p in b.passages])

    def test_missing_or_empty_folder_imports_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "empty.md").write_text("   \n", encoding="utf-8")
            for folder in (Path(tmp), Path(tmp) / "nope"):
                idx = app.build_index(folder)
                self.assertEqual((idx.documents, idx.passages), ([], []))
                self.assertEqual(idx.search("chain rule"), {"query": "chain rule", "keyword": [], "tfidf": []})

    def test_search_returns_source_and_passage_ids(self):
        r = app.build_index(SAMPLES).search("chain rule")
        self.assertTrue(r["keyword"])
        top = r["keyword"][0]
        self.assertEqual(top["source_id"], "sample")
        self.assertIn("chain rule", top["text"])
        self.assertIn("chain", top["matched"])

    def test_query_length_and_k_are_bounded(self):
        r = app.build_index(SAMPLES).search("x" * 5000, k=999)
        self.assertEqual(len(r["query"]), app.MAX_QUERY_CHARS)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.INDEX = app.build_index(SAMPLES)
        cls.server = app.serve(port=0, host="127.0.0.1")
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type"), resp.read().decode("utf-8")

    def test_health(self):
        status, ctype, body = self.get("/health")
        data = json.loads(body)
        self.assertEqual((status, ctype, data["status"]), (200, "application/json", "ok"))
        self.assertEqual(data["sources"], 1)
        self.assertIn("commit", data)

    def test_status_lists_sources_and_planned_work(self):
        data = json.loads(self.get("/api/status")[2])
        self.assertEqual(data["sources"][0]["id"], "sample")
        self.assertIn("gap report", data["built"])
        self.assertIn("job posting fetch (Greenhouse, admin only)", data["built"])
        self.assertIn("harness + run log (fixed plan, guardrails, claim check)", data["built"])
        self.assertIn("model-chosen tool calls", data["planned"])

    def test_search_route(self):
        data = json.loads(self.get("/api/search?q=optimization")[2])
        self.assertEqual(data["keyword"][0]["source_id"], "sample")

    def test_page_assets_are_served(self):
        page = self.get("/")[2]
        for asset, ctype in (("/static/style.css", "text/css"), ("/static/app.js", "javascript")):
            self.assertIn(asset, page)
            status, got, _ = self.get(asset)
            self.assertEqual(status, 200)
            self.assertIn(ctype, got)

    def test_page_and_traversal_guard(self):
        self.assertIn("AI Job Finder", self.get("/")[2])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/static/../app.py")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
