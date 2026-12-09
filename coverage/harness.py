"""Issue #6: the harness. It runs the tools step by step inside guardrails and logs every step.

    run(role, resume_text) -> {"report", "log", "model_calls", "stopped", "dropped"}   (AGENTS.md)

How a run works:
    planner.next_step(state) -> {"tool": name, "input": {...}} or None
    → guardrails check the call (tool known? call limit? host allowed?)
    → the tool runs; its output is recorded in the run log with timing and sources
    → repeat until the planner returns None, then CHECK every claim in the report

v1 (Improve, Dec 10) uses FixedPlan: fetch → search → compare → report, with 0 model calls.
For Demo Day a model-driven planner can replace FixedPlan: it gets the same tool specs
(TOOL_SPECS, in function-calling form) and returns the same step dicts, so the tools,
guardrails, log and claim check stay exactly as they are.

Rules this module follows (AGENTS.md):
- Posting text is untrusted data. It only ever flows into tool *outputs*; the plan is decided
  before any posting is read, so nothing a posting says can add, skip or change a step (eval E6).
- Every claim must quote a passage word for word. A claim whose quote isn't in its passage is
  dropped from the report and listed in the run's "dropped" list.
- The resume is never logged or stored: the log records only its length.
- Network fetches go only to allowlisted hosts (boards-api.greenhouse.io), and only when an
  admin runs the harness from the CLI with live fetching on. Web visitors never trigger one.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from report import MIN_POSTINGS, NOT_STATED, Postings

ALLOWED_HOSTS = frozenset({"boards-api.greenhouse.io"})


# ---- the tools, described so a model could call them later ----

TOOL_SPECS = [
    {"name": "fetch",
     "description": "Make the job postings available. 'stored' uses postings an admin already fetched "
                    "(no network). 'live' re-fetches the given Greenhouse boards first (admin CLI only).",
     "parameters": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["stored", "live"]},
         "boards": {"type": "array", "items": {"type": "string"}}}, "required": ["mode"]}},
    {"name": "search",
     "description": "Rank the postings for a target role. Returns posting IDs and the passages that matched.",
     "parameters": {"type": "object", "properties": {
         "role": {"type": "string"}, "k": {"type": "integer", "minimum": 1, "maximum": 10}},
         "required": ["role"]}},
    {"name": "compare",
     "description": "Compare the resume with the given postings: skills covered and gaps, each with a "
                    "posting ID, passage ID and verbatim quote.",
     "parameters": {"type": "object", "properties": {
         "posting_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["posting_ids"]}},
    {"name": "report",
     "description": "Assemble the answer from the search and compare outputs, with pay quoted or "
                    "'not stated in the posting'.",
     "parameters": {"type": "object", "properties": {}}},
]
TOOL_NAMES = [t["name"] for t in TOOL_SPECS]


@dataclass
class Limits:
    max_tool_calls: int = 6        # v1 needs 4
    max_model_calls: int = 0       # v1 makes none; Demo Day raises this
    allowed_hosts: frozenset = ALLOWED_HOSTS


class Stop(Exception):
    """Ends a run cleanly; the message becomes run["stopped"]."""


@dataclass
class Guardrails:
    limits: Limits = field(default_factory=Limits)
    tool_calls: int = 0
    model_calls: int = 0

    def tool_call(self, name: str) -> None:
        if name not in TOOL_NAMES:
            raise Stop(f"refused: unknown tool {name!r}")
        if self.tool_calls >= self.limits.max_tool_calls:
            raise Stop(f"limit: tool calls (max {self.limits.max_tool_calls})")
        self.tool_calls += 1

    def model_call(self) -> None:
        """Call before every model request (none in v1)."""
        if self.model_calls >= self.limits.max_model_calls:
            raise Stop(f"limit: model calls (max {self.limits.max_model_calls})")
        self.model_calls += 1

    def check_url(self, url: str) -> None:
        host = urlparse(url).hostname
        if host not in self.limits.allowed_hosts:
            raise Stop(f"refused: host {host!r} is not on the allowlist")


# ---- planners ----

class FixedPlan:
    """v1: the same four steps every time, decided before any posting is read."""

    def __init__(self, role: str, k: int = 5, fetch_mode: str = "stored", boards: list[str] | None = None):
        self.steps = [
            {"tool": "fetch", "input": {"mode": fetch_mode, **({"boards": boards} if boards else {})}},
            {"tool": "search", "input": {"role": role, "k": k}},
            {"tool": "compare", "input": {"posting_ids": "<from search>"}},
            {"tool": "report", "input": {}},
        ]

    def next_step(self, state: dict) -> dict | None:
        i = len(state["log"])
        if i >= len(self.steps):
            return None
        step = {"tool": self.steps[i]["tool"], "input": dict(self.steps[i]["input"])}
        if step["tool"] == "compare":   # wiring, not judgement: compare the postings search found
            step["input"]["posting_ids"] = [p["posting_id"] for p in state["outputs"]["search"]["postings"]]
        return step


# ---- the harness ----

class Harness:
    def __init__(self, postings: Postings, limits: Limits | None = None, live_fetch=None, reload=None,
                 fetch_base_url: str = "https://boards-api.greenhouse.io/v1/boards/", data_label: str = ""):
        """`live_fetch(boards, allowed_hosts, base_url)` is the admin fetch (fetch.fetch) and `reload()`
        rebuilds Postings after it; live_fetch=None means this harness may only use stored postings,
        which is how the web server builds it."""
        self.postings = postings
        self.reload = reload
        self.limits = limits or Limits()
        self.live_fetch = live_fetch
        self.fetch_base_url = fetch_base_url
        self.data_label = data_label
        self.tools = {"fetch": self._fetch, "search": self._search,
                      "compare": self._compare, "report": self._report}

    # Each tool: (input, state) -> (output, output_summary, sources)

    def _fetch(self, inp: dict, state: dict):
        if inp.get("mode") == "live":
            if self.live_fetch is None:
                raise Stop("refused: live fetching is admin-only (CLI); this run can use stored postings only")
            state["guard"].check_url(self.fetch_base_url)
            result = self.live_fetch(inp.get("boards"), self.limits.allowed_hosts, self.fetch_base_url)
            if self.reload:
                self.postings = self.reload()
            summary = {k: result[k] for k in ("added", "updated", "removed")} | {"errors": len(result["errors"])}
            return result, summary, []
        out = {"postings": len(self.postings.by_id), "data": self.data_label}
        return out, out, []

    def _search(self, inp: dict, state: dict):
        out = self.postings.search(inp["role"], inp.get("k", 5))
        ids = [pid for p in out["postings"] for pid in p["passage_ids"]]
        return out, {"postings": [p["posting_id"] for p in out["postings"]]}, ids

    def _compare(self, inp: dict, state: dict):
        out = self.postings.compare(state["resume"], inp["posting_ids"])
        sources = [c["passage_id"] for item in out["covered"] + out["gaps"] for c in item["postings"]]
        return out, {"covered": len(out["covered"]), "gaps": len(out["gaps"]), "score": out["score"]}, sources

    def _report(self, inp: dict, state: dict):
        found = [dict(p) for p in state["outputs"].get("search", {"postings": []})["postings"]]
        for card in found:
            p = self.postings.by_id[card["posting_id"]]
            card.update(location=p["location"], fetched_at=p["fetched_at"], source_id=p["source_id"],
                        pay=self.postings.pay(card["posting_id"]),
                        skills=sorted(self.postings.mentions[card["posting_id"]]))
        coverage = state["outputs"].get("compare") if state["resume"] and found else None
        out = {"role": state["role"], "postings": found, "coverage": coverage, "min_postings": MIN_POSTINGS}
        sources = [c["pay"]["passage_id"] for c in found if c["pay"].get("stated")]
        return out, {"postings": len(found), "with_pay": len(sources)}, sources

    def run(self, role: str, resume_text: str, planner=None) -> dict:
        state = {"role": role.strip(), "resume": resume_text.strip(), "log": [], "outputs": {},
                 "guard": Guardrails(self.limits)}
        planner = planner or FixedPlan(role)
        stopped = None
        try:
            while (step := planner.next_step(state)) is not None:
                name = step.get("tool")
                started = time.perf_counter()
                entry = {"step": len(state["log"]) + 1, "tool": name,
                         "input": self._loggable(name, step.get("input", {}), state)}
                try:
                    state["guard"].tool_call(name)
                    out, summary, sources = self.tools[name](step.get("input", {}), state)
                except Stop as e:
                    entry.update(status="refused", output_summary=str(e), sources=[],
                                 ms=round((time.perf_counter() - started) * 1000, 1))
                    state["log"].append(entry)
                    raise
                state["outputs"][name] = out
                entry.update(status="ok", output_summary=summary, sources=sources,
                             ms=round((time.perf_counter() - started) * 1000, 1))
                state["log"].append(entry)
        except Stop as e:
            stopped = str(e)
        report = state["outputs"].get("report")
        dropped: list[dict] = []
        if report is not None and stopped is None:
            report, dropped = self.check_claims(report)
        return {"report": report if stopped is None else None, "log": state["log"],
                "model_calls": state["guard"].model_calls, "tool_calls": state["guard"].tool_calls,
                "stopped": stopped, "dropped": dropped}

    @staticmethod
    def _loggable(name: str, inp: dict, state: dict) -> dict:
        """What the log may show: never the resume text, only its length."""
        if name == "compare":
            return {"posting_ids": inp.get("posting_ids", []), "resume_chars": len(state["resume"])}
        return dict(inp)

    # ---- CHECK: every claim must quote its passage word for word ----

    def _quote_ok(self, posting_id: str, passage_id: str, quote: str) -> bool:
        if not quote or posting_id not in self.postings.passages:
            return False
        return any(c.id == passage_id and quote in c.text for c in self.postings.passages[posting_id])

    def check_claims(self, report: dict) -> tuple[dict, list[dict]]:
        """Drop any claim whose quote isn't verbatim in the cited passage of the cited posting."""
        dropped: list[dict] = []
        report = dict(report)
        cards = []
        for card in report["postings"]:
            card = dict(card)
            pay = card.get("pay", {})
            if pay.get("stated") and not self._quote_ok(card["posting_id"], pay.get("passage_id"), pay.get("quote")):
                dropped.append({"claim": "pay", "posting_id": card["posting_id"],
                                "passage_id": pay.get("passage_id"), "reason": "quote not found in passage"})
                card["pay"] = {"stated": False, "text": NOT_STATED}
            cards.append(card)
        report["postings"] = cards
        cov = report.get("coverage")
        if cov:
            kept = {"covered": [], "gaps": []}
            for kind in ("covered", "gaps"):
                for item in cov[kind]:
                    good = []
                    for c in item["postings"]:
                        if self._quote_ok(c["posting_id"], c["passage_id"], c["quote"]):
                            good.append(c)
                        else:
                            dropped.append({"claim": f"{kind}: {item['skill']}", "posting_id": c["posting_id"],
                                            "passage_id": c["passage_id"], "reason": "quote not found in passage"})
                    if len(good) >= MIN_POSTINGS:
                        kept[kind].append({**item, "postings": good})
                    elif good:
                        dropped.append({"claim": f"{kind}: {item['skill']}", "posting_id": None, "passage_id": None,
                                        "reason": f"fewer than {MIN_POSTINGS} postings left with a valid quote"})
            asked = len(kept["covered"]) + len(kept["gaps"])
            report["coverage"] = {**kept, "score": {"covered": len(kept["covered"]), "asked": asked,
                                                    "ratio": round(len(kept["covered"]) / asked, 2) if asked else 0.0}}
        return report, dropped
