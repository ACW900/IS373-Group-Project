// Coverage page logic. Plain JS, no libraries. All server text goes in through textContent.
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

function emptyState(title, body) {
  const box = el("div", "empty");
  box.append(el("strong", null, title), document.createTextNode(body));
  return box;
}

// ---- report (issue #8) ----
const postingName = {};   // posting_id -> "Title, Company" for gap citations
const postingTag = {};    // posting_id -> short label: "P1" for test postings, the company for live ones

function postingCard(p) {
  const card = el("article", "result");
  const top = el("div", "result-top");
  top.append(el("span", "result-title", p.title), el("span", "score", `score ${p.score}`));
  card.append(top, el("p", "result-meta", `${p.company} · ${p.location} · fetched ${p.fetched_at}`));
  if (p.pay.stated) {
    const pay = el("p", "pay");
    pay.append(el("strong", null, "Pay: "), document.createTextNode(`“${p.pay.quote}”`));
    card.append(pay);
  } else {
    card.append(el("p", "pay none", `Pay: ${p.pay.text}`));
  }
  const tags = el("div", "tags");
  tags.append(el("span", "tag", p.source_id === "SYN" ? p.posting_id.toUpperCase() : `Greenhouse ${p.posting_id}`));
  p.skills.forEach((s) => tags.append(el("span", "tag sage", s)));
  card.append(tags);
  if (p.url) {
    const link = el("p", "link");
    const a = el("a", null, "Open the original posting");
    a.href = p.url; a.target = "_blank"; a.rel = "noopener noreferrer";
    link.append(a);
    card.append(link);
  } else {
    card.append(el("p", "link muted", "No link to the original posting."));
  }
  return card;
}

function skillItem(item, withQuotes) {
  const li = el("li");
  li.append(el("span", "skill-name", item.skill),
    el("span", "skill-count", `asked by ${item.postings.map((c) => postingTag[c.posting_id] || c.posting_id).join(", ")}`));
  if (withQuotes) {
    item.postings.forEach((c) => {
      const q = el("blockquote", "quote", `“${c.quote}”`);
      q.append(el("cite", "mono", `${postingName[c.posting_id]} · ${c.passage_id}`));
      li.append(q);
    });
  }
  return li;
}

function setMeter(ratio) {
  const value = document.querySelector("#meter .ring .value");
  value.setAttribute("stroke-dasharray", `${Math.round(ratio * 100)} 100`);
}

function renderReport(r) {
  const matches = $("matches");
  matches.textContent = "";
  r.postings.forEach((p) => {
    postingName[p.posting_id] = `${p.title}, ${p.company}`;
    postingTag[p.posting_id] = p.source_id === "SYN" ? p.posting_id.toUpperCase() : p.company;
  });
  showDataNotice(r.data_kind, r.data);
  $("results-sub").textContent = r.postings.length
    ? `${r.postings.length} best ${r.postings.length === 1 ? "match" : "matches"} for "${r.role}"`
    : `No matches for "${r.role}"`;
  if (!r.postings.length) {
    matches.append(emptyState("No matching postings", "Try a broader role, like \"data engineer\" or \"IT support\"."));
  }
  r.postings.forEach((p) => matches.append(postingCard(p)));

  const covered = $("covered"), gaps = $("gaps");
  covered.textContent = ""; gaps.textContent = "";
  const c = r.coverage;
  if (!c) {
    setMeter(0);
    $("score-big").textContent = "—";
    $("score-small").textContent = r.postings.length ? "Paste a resume to see coverage" : "No postings to compare";
    gaps.append(emptyState("No comparison yet", r.postings.length
      ? "Paste your resume and search again to see which skills are missing."
      : "Gaps need at least one matching posting."));
    return;
  }
  setMeter(c.score.ratio);
  $("score-big").textContent = c.score.asked ? `${Math.round(c.score.ratio * 100)}%` : "—";
  $("score-small").textContent = c.score.asked
    ? `${c.score.covered} of ${c.score.asked} skills these postings ask for`
    : `No skill appears in ${r.min_postings} or more of these postings`;
  if (c.covered.length) {
    const list = el("ul", "skill-list");
    c.covered.forEach((item) => list.append(skillItem(item, false)));
    covered.append(list);
  }
  if (!c.gaps.length) {
    gaps.append(emptyState("No gaps", c.score.asked
      ? "Your resume shows every skill that 2 or more of these postings ask for."
      : "Nothing is asked by 2 or more postings, so there is nothing to compare."));
    return;
  }
  const list = el("ul", "skill-list");
  c.gaps.forEach((item) => list.append(skillItem(item, true)));
  gaps.append(list);
}


function showDataNotice(kind, label) {
  const notice = $("data-notice");
  notice.textContent = "";
  notice.append(el("strong", null, kind === "live" ? "Live data: " : "Note: "), document.createTextNode(
    kind === "live" ? `${label}. Quotes are short excerpts; open the posting for the full text.` : label));
}

// ---- AI summary (RAG generation step) ----
function renderSummary(sm) {
  const box = $("ai-summary"), body = $("ai-summary-body");
  body.textContent = "";
  if (!sm) { box.hidden = true; return; }
  box.hidden = false;
  if (!sm.sentences.length) {
    body.append(emptyState("No summary this time", sm.skipped || "The model's sentences didn't pass the citation check, so none are shown."));
    return;
  }
  const refs = [];
  const para = el("p", "summary-text");
  sm.sentences.forEach((s) => {
    para.append(document.createTextNode(s.text + " "));
    s.sources.forEach((src) => {
      let n = refs.findIndex((r) => r.passage_id === src.passage_id) + 1;
      if (!n) { refs.push(src); n = refs.length; }
      para.append(el("sup", "mono", `[${n}]`));
    });
    para.append(document.createTextNode(" "));
  });
  body.append(para);
  const list = el("ol", "summary-refs");
  refs.forEach((src) => {
    const li = el("li");
    li.append(el("span", null, `${src.company}, ${src.title}: `), el("q", null, src.quote), document.createTextNode(" "));
    if (src.url) { const a = el("a", "mono", src.passage_id); a.href = src.url; a.target = "_blank"; a.rel = "noopener noreferrer"; li.append(a); }
    else li.append(el("span", "mono", src.passage_id));
    list.append(li);
  });
  body.append(list);
  $("ai-summary-sub").textContent = `Written by ${sm.model} from the quoted passages only. Every sentence cites a passage; sentences that don't are removed before you see them.`;
}

// ---- run log (issue #6) ----
function describe(v) {
  if (v == null) return "";
  if (typeof v !== "object") return String(v);
  return Object.entries(v).map(([k, x]) => `${k}: ${Array.isArray(x) ? (x.length > 6 ? `${x.length} items` : x.join(", ")) : (x && typeof x === "object" ? describe(x) : x)}`).join(" · ");
}

function renderRun(run) {
  const box = $("run-log");
  box.textContent = "";
  if (!run) return;
  const table = el("table", "log-table");
  const head = el("tr");
  ["#", "Tool", "In", "Out", "Passages", "Time"].forEach((h) => head.append(el("th", null, h)));
  table.append(head);
  run.log.forEach((e) => {
    const row = el("tr", e.status === "ok" ? null : "refused");
    row.append(el("td", "mono", String(e.step)), el("td", "mono", e.tool), el("td", null, describe(e.input)),
      el("td", null, describe(e.output_summary)), el("td", "mono", String(e.sources.length)), el("td", "mono", `${e.ms} ms`));
    table.append(row);
  });
  box.append(table);
  const facts = [`${run.tool_calls} tool calls`, `${run.model_calls} model calls`,
    run.stopped ? `stopped: ${run.stopped}` : "finished",
    run.dropped.length ? `${run.dropped.length} claims dropped (no verbatim quote)` : "every claim checked against its passage"];
  box.append(el("p", "run-facts muted", facts.join(" · ")));
  run.dropped.forEach((d) => box.append(el("p", "run-facts muted", `Dropped ${d.claim} (${d.posting_id || "—"}): ${d.reason}`)));
}

async function loadStatus() {
  try {
    const s = await (await fetch("/api/status")).json();
    const list = $("feature-list");
    list.textContent = "";
    s.built.forEach((b) => { const li = el("li"); li.append(el("span", "dot done"), document.createTextNode(b)); list.append(li); });
    s.planned.forEach((p) => { const li = el("li", "muted"); li.append(el("span", "dot todo"), document.createTextNode(p + " (planned)")); list.append(li); });
    $("stat-sources").textContent = s.sources.length;
    $("stat-passages").textContent = s.passage_count;
    $("stat-key").textContent = s.has_key ? "on" : "off";
    const live = s.postings && s.postings.live;
    if (live) {
      showDataNotice("live", `${live} current tech roles from ${s.postings.boards} company career boards (Greenhouse), fetched ${String(s.postings.last_fetch).slice(0, 10)}`);
    } else {
      showDataNotice("none", "no job postings have been fetched yet, so searches will come back empty.");
    }
    const version = `version ${String(s.commit).slice(0, 7)}`;
    $("version").textContent = `${version[0].toUpperCase()}${version.slice(1)} · built ${s.built_at}`;
    $("footer-version").textContent = version;
  } catch (err) {
    $("feature-list").textContent = "Couldn't reach the server.";
  }
}

$("search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const role = $("role").value.trim();
  if (!role) return;
  const btn = $("search-btn");
  btn.disabled = true;
  btn.textContent = "Searching…";
  try {
    // POST, so the resume never appears in a URL or a server log.
    const res = await fetch("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, resume: $("resume").value }),
    });
    const data = await res.json();
    renderRun(data.run);
    if (!res.ok) throw new Error(data.error || "error");
    renderReport(data);
    renderSummary(data.summary);
  } catch (err) {
    $("matches").replaceChildren(emptyState("Something went wrong",
      err.message && err.message !== "error" ? err.message : "The server didn't answer. Try again in a moment."));
  } finally {
    btn.disabled = false;
    btn.textContent = "Find matching jobs";
    $("results").scrollIntoView({ behavior: "smooth", block: "start" });
  }
});

// The hosted demo starts with the SYNTHETIC resume R1 filled in (issue #8).
async function loadSampleResume() {
  try {
    const r = await (await fetch("/api/sample-resume")).json();
    if (!$("resume").value) {
      $("resume").value = r.text;
      $("resume-hint").textContent = `Filled in with ${r.label}. Replace it with your own to try it.`;
    }
  } catch (err) { /* leave the box empty */ }
}

loadStatus();
loadSampleResume();
