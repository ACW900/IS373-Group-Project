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

// Show a passage with the matched words highlighted, built from text nodes only.
function highlighted(text, words) {
  const p = el("p");
  const short = text.length > 320 ? text.slice(0, 320).trimEnd() + "…" : text;
  if (!words || !words.length) { p.textContent = short; return p; }
  const pattern = new RegExp("\\b(" + words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi");
  let last = 0;
  for (const m of short.matchAll(pattern)) {
    p.append(document.createTextNode(short.slice(last, m.index)), el("mark", null, m[0]));
    last = m.index + m[0].length;
  }
  p.append(document.createTextNode(short.slice(last)));
  return p;
}

function renderMatches(role, data, passageCount) {
  const box = $("matches");
  box.textContent = "";
  const hits = data.keyword.length ? data.keyword : data.tfidf;
  if (!passageCount) {
    $("results-sub").textContent = `Search for "${role}"`;
    box.append(emptyState("No job postings imported yet",
      "Postings from company career boards arrive with the fetch tool, which is being built now. Search works as soon as they're in."));
    return;
  }
  if (!hits.length) {
    $("results-sub").textContent = `No matches for "${role}"`;
    box.append(emptyState("No matching postings", "Try a broader role, like \"data engineer\" or \"software developer\"."));
    return;
  }
  $("results-sub").textContent = hits.length === 1 ? `Best match for "${role}"` : `${hits.length} best matches for "${role}"`;
  hits.forEach((h) => {
    const card = el("article", "result");
    const top = el("div", "result-top");
    top.append(el("span", "result-title", h.title || h.source_id), el("span", "score", `score ${h.score}`));
    card.append(top, highlighted(h.text, h.matched));
    const tags = el("div", "tags");
    tags.append(el("span", "tag", h.source_id));
    tags.append(el("span", "tag sage mono", h.passage_id));
    (h.matched || []).forEach((w) => tags.append(el("span", "tag sage", w)));
    card.append(tags);
    box.append(card);
  });
}

let passageCount = 0;

async function loadStatus() {
  try {
    const s = await (await fetch("/api/status")).json();
    passageCount = s.passage_count;
    const list = $("feature-list");
    list.textContent = "";
    s.built.forEach((b) => { const li = el("li"); li.append(el("span", "dot done"), document.createTextNode(b)); list.append(li); });
    s.planned.forEach((p) => { const li = el("li", "muted"); li.append(el("span", "dot todo"), document.createTextNode(p + " (planned)")); list.append(li); });
    $("stat-sources").textContent = s.sources.length;
    $("stat-passages").textContent = s.passage_count;
    $("stat-key").textContent = s.has_key ? "on" : "off";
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
    const data = await (await fetch("/api/search?q=" + encodeURIComponent(role))).json();
    renderMatches(role, data, passageCount);
  } catch (err) {
    $("matches").replaceChildren(emptyState("Something went wrong", "The server didn't answer. Try again in a moment."));
  } finally {
    btn.disabled = false;
    btn.textContent = "Find matching jobs";
    $("results").scrollIntoView({ behavior: "smooth", block: "start" });
  }
});

loadStatus();
