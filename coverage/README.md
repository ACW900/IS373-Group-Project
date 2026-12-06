# Coverage: AI job finder (IS373 group project)

The app for our group project: an AI harness on a RAG app that finds current job postings, matches them to a resume, and reports skill coverage and gaps with every claim cited (plan: [group record](../README.md)). It has a **foundation** that imports source files, splits them into traceable passages, and compares keyword (BM25) with TF-IDF search side by side, and a **report** (issue #8) that ranks postings for a target role and shows skill coverage and gaps, each quoted from a posting. Until the fetch tool lands, the report runs on the SYNTHETIC fixtures P1–P5. Fetching live postings (#5) and the harness loop (#6) are **planned**.

- **Hosted:** https://coverage.trifffling.com (deployed by CI, see [DEPLOY.md](DEPLOY.md))
- **Standard-library Python only.** No `pip install`, no model downloads.
- **No Gemini calls yet.** The Gemini client is included for later vector matching.

## Our data

Put source files (`.md` or `.txt`) in [`data/sources/`](data/sources/). It ships **empty on purpose**: none of the individual app's course handouts or club fixtures were copied. Each file becomes one source; its file name (without the extension) is the source ID, and passages get IDs like `n01#3`. Every source must be listed in the group record's source manifest, and synthetic fixtures must say so in the file.

## Run it locally

```bash
cd coverage
python3 app.py                                  # http://localhost:8000
python3 -m unittest discover -s tests -v        # no key or internet needed
```

## Files

```text
app.py               web server: /health, /api/status, /api/search, /api/sample-resume, POST /api/report, the page
report.py            issue #8 tools: search (rank postings), compare (coverage + gaps with quotes), pay, report
glassbox/            retrieval engine reused from Dylan's individual app (see Provenance)
static/              the page: index.html, style.css (blue/sage/white), app.js; no libraries
data/sources/        our source files (empty for now)
tests/               unit + server tests; sample_sources/ holds a synthetic test file only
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

**New for the group project:** `app.py`, `static/` (page, styles, script), `tests/test_coverage.py` (the engine tests in it are adapted from the individual app), `Dockerfile`, `compose.yaml`, `DEPLOY.md`, and the CI workflow. `Dockerfile` and `compose.yaml` follow the individual app's hardened setup.

## Limits

- Search is exact over every passage; fine for a few hundred passages.
- TF-IDF only captures word overlap, not meaning. Gemini vector matching comes later.
- Sources are read at start-up; adding a file needs a redeploy.
- Text inside sources is shown as text, never executed.
