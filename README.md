# IS373 Group Record: Common Exam Note Coverage Checker

**Team:** Alex Wiemer ([ACW900](https://github.com/ACW900)) · Dylan Hrusko ([DylanJHrusko](https://github.com/DylanJHrusko)) · **Course:** IS373, NJIT, Fall 2026

**Stage:** Checked Release, updated Dec 3, 2026. A **foundation** of the app is hosted at **https://coverage.trifffling.com** (commit `9f87f47`, `observed hosted`): import, traceable passages and keyword vs. TF-IDF search. The coverage report, gap list and review step are **not built yet** and stay `planned`. The Plan text below is from Nov 17, 2026.
**Status labels:** `planned` · `observed locally` · `observed in CI` · `observed hosted`. A plan or an expected answer is not an executed test.

**Origin:** this project builds on our IS247 Group 6 concept, a note-sharing platform for classmates (IS247 Group 6: Christian M, Matthew P, Dylan H, Alex W). IS247 covers the user-experience design; this IS373 project builds a working content system from it.

<details>
<summary><strong>3. Group content system + problem research</strong> (click to open)</summary>

## 3. Group content system + problem research

### Index

| Item | Where | Status |
|---|---|---|
| Project ideas (one each) + choice | [A](#a-project-ideas-one-each) | two ideas shared, decision open |
| Reader, problem and question | [B](#b-reader-problem-and-question) | decided |
| Source manifest | [C](#c-source-manifest) | written (synthetic fixtures, labeled) |
| Workflow | [D](#d-workflow) | decided |
| Two approaches compared + choice | [E](#e-two-approaches-compared) | chosen (provisional) |
| Vector, graph or both | [F](#f-vector-graph-or-both) | vector + keyword baseline |
| User stories | [G](#g-user-stories) | written, all planned |
| Evaluation set | [H](#h-evaluation-set) | written before any run |
| Owner / reviewer split | [I](#i-owner--reviewer-split) | proposed split; tracked as issues [#1](https://github.com/ACW900/IS373-Group-Project/issues/1) (done) and [#2](https://github.com/ACW900/IS373-Group-Project/issues/2) (open) |
| Hosting, cost and limits | [J](#j-hosting-cost-and-limits) | foundation **observed hosted** Dec 3, 2026: [coverage.trifffling.com](https://coverage.trifffling.com) |
| Peer check + changed / checked / next | [K](#k-peer-check-and-changed--checked--next) | peer check pending |

---

### A. Project ideas (one each)

| | Idea | From |
|---|---|---|
| **Idea 1** | **Common exam note coverage checker:** compare notes from different sections against a common exam's topic list, and show which topics are covered, by which notes, and which are missing. | Alex |
| **Idea 2** | **Canonical book research assistant:** a reader adds books they own to their library, and the system answers research questions using only passages from those books. Every answer cites the book, chapter and passage, and it says "not found in your library" instead of guessing, so research is faster without hallucinated facts or quotes. | Dylan |

**Decision: open.** We are sharing both ideas and have not picked one yet. Sections B–K below currently detail Idea 1.

- **Case for Idea 1 (Alex):** It builds on the note-sharing problem we already researched in IS247, so it helps both classes, and it fits the IS373 "information isolation" problem (source coverage, traceable comparisons, honest gaps).
- **Case for Idea 2 (Dylan):** What a reader needs is spread across many books, and checking what each book actually says about a topic is slow. A general chatbot will answer from memory and can invent quotes or facts. Idea 2 only retrieves from books the reader added and owns, shows the exact passages it used, and reports when the library doesn't cover a question. It fits the IS373 content ETL problem (import books → split into cited passages → retrieve → reviewable answer with sources).
- **Idea 2 sources and limits:** the system only pulls from books the reader adds themselves or owns; it never fetches or shares outside books. Because most books are copyrighted, a public hosted demo would use public-domain texts (for example from Project Gutenberg), and a reader's own copyrighted books stay private to their library.

---

### B. Reader, problem and question

| | |
|---|---|
| **IS373 problem type** | Information isolation |
| **Reader** | A student in a multi-section course that has a **common exam** |
| **Problem** | Every section takes the same exam, but each professor covers the material a little differently. A student's notes can miss topics another section covered, and those topics still show up on the exam. |
| **Question the system answers** | "Which topics on the exam topic list are missing or thin in my notes, and which notes cover them?" |
| **What the reader gets** | For each exam topic: the note passages that cover it (with source IDs), side by side, plus a list of topics **no** notes cover |
| **Demo course** | **Calculus I (Math 111)** as the example, since it's a large multi-section course with a common exam. The topic list and notes are **synthetic, written by us**, so the demo doesn't depend on anyone else's material. |

**How this differs from our individual RAG apps:** it isn't a chatbot. It compares several sources against a fixed topic list and reports coverage and gaps.

---

### C. Source manifest

**Rule:** we don't import classmates' notes, professors' slides or anyone's private work. Every source below is a **synthetic fixture written by us for the demo, and labeled as synthetic**. Real course material would need permission first.

| ID | What | Author | Version | Permission | What it's for |
|---|---|---|---|---|---|
| T01 | Calculus I common-exam topic list (10 topics) | us, synthetic | v1, Nov 2026 | ours | The fixed list every note set is checked against |
| N01 | "Section A" notes: limits, continuity, derivative definition, power/product/quotient rules, chain rule, implicit differentiation | us, synthetic | v1 | ours | Normal coverage |
| N02 | "Section B" notes: "differentiation shortcuts" (rules in different words), related rates, optimization, L'Hôpital's rule, linear approximation | us, synthetic | v1 | ours | Paraphrased coverage |
| N03 | "Section C" notes: Riemann sums, antiderivatives, Fundamental Theorem of Calculus, u-substitution, optimization, plus one passage about exam logistics | us, synthetic | v1 | ours | Overlap + an off-topic passage |
| N04 | One student's incomplete notes: limits and chain rule only | us, synthetic | v1 | ours | Gap detection |

**T01 topics:** limits · continuity · derivative definition · differentiation rules (power, product, quotient) · chain rule · implicit differentiation · related rates · optimization · Mean Value Theorem · Fundamental Theorem of Calculus.
*The Mean Value Theorem is deliberately left out of every note set, so the system has one true gap to find.*

---

### D. Workflow

```text
permission check (all fixtures are ours and labeled synthetic)
  → import T01 + N01–N04, each with a source ID and version
  → clean: strip formatting, split notes by heading/topic, remove duplicate passages
  → represent: T01 topics as fixed items; note passages as chunks
               (source ID, section, passage ID, text)
  → match: for each topic, find the note passages that cover it
           (keyword baseline + vector similarity)
  → no AI generation at first: show the source passages themselves
  → review: a person can mark a match "doesn't really cover it", which moves the topic toward the gap list
  → deliver: coverage report page (topic → covering passages side by side → gaps)
```

---

### E. Two approaches compared

| | Approach 1: keyword match | Approach 2: meaning match (vector) |
|---|---|---|
| How | Search each topic's words in the notes (SQLite FTS5) | Embed topics and note passages; match by similarity (sqlite-vec) |
| Strength | Simple, fast, easy to explain why something matched | Catches notes that cover a topic in different words (N02's "differentiation shortcuts") |
| Weakness | Misses paraphrases, so gaps look bigger than they are | Can match something related but wrong; a similarity score isn't proof |
| How we'll check it | Run H1–H5 | Run H1–H5 and compare with Approach 1 |

**Choice (provisional): vector matching, with keyword matching kept as the baseline.** H2 (paraphrase) is the case we expect the keyword baseline to miss. **Fallback:** if vector matching isn't working by Build, ship the keyword version with the gap report and label the limit.

---

### F. Vector, graph or both

**Vector, with a keyword baseline.** Our question is "does any note talk about this topic," which is a meaning match. A **graph** (topic → subtopic → passage) could later show how topics connect, for example that the chain rule leads into implicit differentiation, but we don't need typed relationships to answer the main question. We'll revisit it at Improve.

---

### G. User stories

| # | Story | Check | Status |
|---|---|---|---|
| 1 | As a student, I can see which exam topics my notes don't cover. | Checking N04 against T01 lists the 8 topics N04 leaves out. Checking all notes lists only the Mean Value Theorem. | planned |
| 2 | As a student, I can open the exact passage that covers a topic. | Every match shows a source ID + passage ID and opens that passage. | planned |
| 3 | As a student, I can compare notes from different sections side by side for one topic. | "Optimization" shows passages from N02 and N03 next to each other. | planned |
| 4 | As a reviewer, I can mark a match as wrong so it stops counting as coverage. | Mark a match "doesn't really cover it": it no longer counts, and a topic with no other match moves to the gap list. | planned |
| 5 | As the admin, I can re-import notes without creating duplicates or saving bad data. | Import N01 twice: the passage count stays the same. Import an empty file: a clear error, nothing saved. | planned |

---

### H. Evaluation set

Written **before** anything runs. Expected results come from how we wrote the fixtures.

| # | Type | Topic / input | Expected result |
|---|---|---|---|
| H1 | Exact wording | Chain rule | N01, N04 |
| H2 | Paraphrase (different words) | Differentiation rules (power, product, quotient) | N01 and N02 (N02 says "differentiation shortcuts"). The keyword baseline may miss N02. |
| H3 | Covered by one section only | Related rates | N02 only |
| H4 | True gap | Mean Value Theorem | No match, so it's listed as a gap |
| H5 | Off-topic passage | N03's exam-logistics passage | Matches no topic |

**What counts as a pass:** the right source IDs come back, nothing extra counts as coverage, and H4 is reported as a gap instead of a forced match.

---

### I. Owner / reviewer split

Every part has an owner and a **different** reviewer, and we'll link issues and PRs as evidence. *Proposed split, both of us to confirm:*

| Part | Owner | Reviewer | Evidence (issue / PR) |
|---|---|---|---|
| Synthetic fixtures (T01, N01–N04) + import + source IDs | Dylan | Alex | |
| Cleaning, duplicate check, bad-input test | Dylan | Alex | |
| Matching (keyword baseline + vector) | Alex | Dylan | |
| Review step + coverage report page | Alex | Dylan | |
| Hosting + CI (Docker, GitHub Actions, Caddy) | Alex | Dylan | |
| This record + evaluation set + running H1–H5 | both | both | |

**Actual work so far (Dec 3, 2026).** We changed the split into a few issues each person owns:

| Issue | Owner | Reviewer | Status |
|---|---|---|---|
| [#1](https://github.com/ACW900/IS373-Group-Project/issues/1) Glass-box engine + CI/CD + hosting at coverage.trifffling.com | Dylan | Alex | done: [PR #3](https://github.com/ACW900/IS373-Group-Project/pull/3), hosted |
| [#2](https://github.com/ACW900/IS373-Group-Project/issues/2) Agent support: issues → agent PRs → human review | Alex | Dylan | open |

Hosting + CI moved from Alex to Dylan, because the app runs on Dylan's droplet and reuses his existing pipeline. Alex now owns the agent workflow instead.
**Review gap:** Dylan merged PR #3 before Alex reviewed it. Alex's review after the merge is pending; we'll link it here.

---

### J. Hosting, cost and limits

- **Hosting (planned on Nov 17):** Docker container behind Caddy over HTTPS, deployed through a GitHub Actions pipeline like the one Alex already runs (QA → production, health check, rollback).
- **Hosting (observed hosted, Dec 3, 2026):** we chose Dylan's existing droplet instead. **https://coverage.trifffling.com** runs commit `9f87f47` in a hardened Docker container (non-root, read-only filesystem) behind Traefik over HTTPS, next to Dylan's individual app (rag.trifffling.com, which is separate and unchanged).
  - **Pipeline:** push to `main` → GitHub Actions runs unit tests, builds one image, smoke-tests that exact image → pushes `ghcr.io/acw900/is373-group-project:prod` using the workflow's own token → the droplet pulls it (`docker compose pull && up -d`). GitHub has no SSH key to the server. Setup: [coverage/DEPLOY.md](coverage/DEPLOY.md).
  - **Checks:** 18/18 unit tests and the image smoke test (`observed locally` and `observed in CI`: PR run and `main` run both passed); `/health` on the server and publicly returned `"status": "ok"` and `"commit": "9f87f47…"`; the page returned 200 (`observed hosted`).
  - **Code provenance:** the retrieval engine (`coverage/glassbox/`) is copied unchanged from Dylan's individual app at commit `5d511c1`, **without its data**. See [coverage/README.md](coverage/README.md#provenance).
  - **Not yet:** no sources imported (`sources: 0`), no Gemini key in use, no coverage report, gaps or review step.
- **Cost:** no AI generation at first, so the only cost is embeddings for about 50 short passages, which is small and can run on a free tier or a small local model. We'll log real usage instead of guessing.
- **Limits:** import and review controls are admin-only; the public page is read-only. Fixtures are small on purpose. Any instructions written inside a note are treated as text, not commands.

---

### K. Peer check and changed / checked / next

**Peer check** (from a GitHub issue on this repo):
- Peer: `[ ]` · Date: `[ ]` · Issue: `[ ]`
- What they said: `[ ]`
- Our decision / what we changed: `[ ]`

**Changed:** chose the project (Idea 1) and the reader; wrote the source rules and synthetic fixture plan; decided the workflow; compared two approaches and chose vector with a keyword baseline; wrote 5 user stories and a 5-case evaluation set; proposed the owner/reviewer split.
**Checked (actually done):** we reviewed this plan together on Nov 17, 2026. Nothing has been run yet.
**Next:** write the fixtures, confirm the owner/reviewer split as GitHub issues, and build the first import → match → gap report path for **Build, Nov 24**.

**Update, Dec 3, 2026 (Checked Release)**
**Changed:** we're using Dylan's glass-box retrieval engine as the base, without its data, and simplified it so we build the coverage features ourselves. We set up CI/CD to GitHub's container registry and hosted the foundation at coverage.trifffling.com. We cut the split down to two issues (#1 Dylan, #2 Alex), and moved hosting + CI to Dylan.
**Checked (actually done):** unit tests and the image smoke test passed locally and in CI; the hosted `/health` and page were checked (see J). We missed the Build milestone (Nov 24). The fixtures (C), stories (G) and evaluation H1–H5 (H) **have not been run** and stay `planned`.
**Next:** Alex finishes #2 (agent workflow, branch protection) and reviews PR #3 after the merge; then we add the T01 and N01–N04 fixtures to `coverage/data/sources/` and build matching → coverage report → gaps → review, each as an issue with an owner and a different reviewer, before **Improve, Dec 10**.

**Help received:** Claude (an AI assistant) helped Alex prepare the meeting agenda and drafted this record from our decisions, including the synthetic fixture design and the evaluation cases. Claude also helped Dylan word Idea 2 and its case and limits in Section A from Dylan's own idea; Dylan reviewed the text. On Dec 3, 2026, Claude (in Claude Code) worked for Dylan: it wrote issues #1 and #2, wrote the PR #3 code (app, tests, Dockerfile, compose, CI workflow), ran the tests and the local Docker smoke test, built the deploy command that Dylan ran on his droplet (Dylan typed his own passphrase and sudo password), checked the hosted URL, and drafted this update.

</details>
