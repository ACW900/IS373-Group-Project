# Coverage: AI job finder (IS373 group project)

The app for our group project: an AI harness on a RAG app that finds current job postings, matches them to a resume, and reports skill coverage and gaps with every claim cited (plan: [group record](../README.md)). It has a **foundation** that imports source files, splits them into traceable passages, and compares keyword (BM25) with TF-IDF search side by side, and a **report** (issue #8) that ranks postings for a target role and shows skill coverage and gaps, each quoted from a posting. The **fetch tool** (issue #5) pulls current postings from 15 Greenhouse company boards into SQLite (`python3 app.py fetch`, admin only); the page's report runs only on those real postings. The SYNTHETIC fixtures P1–P5 are kept for the unit tests and eval reruns (`"data": "synthetic"` on `POST /api/report`); the page never shows them. Every report is one **harness** run (issue #6): fetch → search → compare → report inside guardrails (host allowlist, tool-call and model-call limits), with a run log the page shows and a check that drops any claim without a verbatim quote. With a Gemini key (secret file on the server) it also runs the **generation** step of the RAG flow: Gemini writes a 2–3 sentence summary from the retrieved quotes only, and any sentence without a valid citation is dropped (`summary.py`).

- **Hosted:** https://coverage.trifffling.com (deployed by CI, see [DEPLOY.md](DEPLOY.md))
- **Standard-library Python only.** No `pip install`, no model downloads.
- **Gemini is optional.** Without a key the app makes no model calls; with one, each search makes exactly 1 (the summary), capped at 8 a minute and 300 a day.

## Our data

Put source files (`.md` or `.txt`) in [`data/sources/`](data/sources/). It ships **empty on purpose**: none of the individual app's course handouts or club fixtures were copied. Each file becomes one source; its file name (without the extension) is the source ID, and passages get IDs like `n01#3`. Every source must be listed in the group record's source manifest, and synthetic fixtures must say so in the file.

## Run it locally

```bash
cd coverage
python3 app.py                                  # http://localhost:8000
python3 app.py fetch                            # fetch live postings into data/local/coverage.db (internet; ~15 s)
python3 app.py run "data engineer" [resume.txt] # one harness run with its log (--live re-fetches first, --synthetic uses P1-P5)
python3 -m unittest discover -s tests -v        # no key or internet needed
```

## Files

```text
app.py               web server: /health, /api/status, /api/search, /api/sample-resume, POST /api/report, the page
report.py            issue #8 tools: search (rank postings), compare (coverage + gaps with quotes), pay, report
harness.py           issue #6 harness: fixed plan, guardrails, run log, claim check
summary.py           RAG generation step: prompt from retrieved quotes, Gemini, citation check
fetch.py             issue #5 fetch tool: Greenhouse → strip HTML → title filter → dedupe → store
posting_store.py     issue #5 SQLite store for fetched postings and the fetch-run log
data/boards.json     the Greenhouse boards we fetch and the title filter (tech roles, no senior titles)
glassbox/            retrieval engine reused from Dylan's individual app (see Provenance)
static/              the page: index.html, style.css (blue/sage/white), app.js; no libraries
data/sources/        our source files (empty for now)
tests/               unit + server tests; sample_sources/ holds a synthetic test file only;
                     fake_greenhouse.py stands in for the Greenhouse API (SYNTHETIC jobs)
Dockerfile           image for the droplet
compose.yaml         production service behind Traefik
DEPLOY.md            droplet setup and deploy steps
```

## Provenance

The `glassbox/` engine and `tests/fake_gemini.py` are copied **unchanged** from Dylan Hrusko's individual RAG app, [DylanJHrusko/is373-individual-record](https://github.com/DylanJHrusko/is373-individual-record) at commit `5d511c1` (`rag-glass-box/`, hosted separately at rag.trifffling.com):

| File | What it does |
|---|---|
| `chunking.py` | load `.md`/`.txt`, clean, split into passages with stable IDs |
| `bm25.py` | keyword baseline |
| `vectors.py` | cosine similarity, TF-IDF vectors, PCA |
| `gemini.py` | Gemini embeddings / generation over REST (not used yet) |
| `store.py` | SQLite embedding cache (not used yet) |
| `config.py` | settings, `.env` and secret-file key loading |

**Not copied:** the chat pipeline, answer generation, knowledge graph, the individual app's page, and all of its data (course handouts, Harbor Club fixtures, SQLite cache).

**New for the group project:** `app.py`, `fetch.py`, `posting_store.py`, `harness.py`, `summary.py`, `tests/fake_greenhouse.py`, `static/` (page, styles, script), `tests/test_coverage.py` (the engine tests in it are adapted from the individual app), `Dockerfile`, `compose.yaml`, `DEPLOY.md`, and the CI workflow. `Dockerfile` and `compose.yaml` follow the individual app's hardened setup.

## Limits

- Search is exact over every passage; fine for a few hundred passages.
- TF-IDF only captures word overlap, not meaning. Gemini vector matching comes later.
- Sources are read at start-up; adding a file needs a redeploy. Fetched postings are picked up without a restart.
- Keyword ranking over live postings is weak for rare words: "junior data engineer" ranks by "junior" (in only 5 of 423 postings, often as "mentor junior engineers"), while "data engineer" finds the real data engineering roles. Vector ranking (Demo Day) should fix this.
- The live data is whatever the 15 boards list that day, worldwide; the page shows each posting's location but doesn't filter by it.
- Text inside sources is shown as text, never executed.
