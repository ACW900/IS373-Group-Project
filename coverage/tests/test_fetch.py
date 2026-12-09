"""Issue #5: the Greenhouse fetch tool, its store, and live postings in the report.

Run: python3 -m unittest discover -s tests -v   (no key or internet needed: a fake
Greenhouse server on 127.0.0.1 stands in for boards-api.greenhouse.io)
"""
from __future__ import annotations

import contextlib
import io
import json
import sqlite3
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
import fake_greenhouse  # noqa: E402
from fetch import (USER_AGENT, FetchError, Throttle, TitleFilter, fetch, get_json,  # noqa: E402
                   html_to_text, load_boards)
from posting_store import PostingStore  # noqa: E402
from postings import load_fixture_postings, passages  # noqa: E402
from report import Postings  # noqa: E402

LOCAL = frozenset({"127.0.0.1"})
CONFIG = {"include_title": ["data", "software", "engineer", "IT", "support", "cloud"],
          "exclude_title": ["senior", "manager"],
          "boards": [{"board": "synthco", "company": "Synthetic Co"},
                     {"board": "othercorp", "company": "Other Corp"},
                     {"board": "missing", "company": "Missing Inc"}]}


class TextAndFilter(unittest.TestCase):
    def test_html_is_unescaped_and_stripped(self):
        raw = ("&lt;p&gt;Intro &amp;amp; more&lt;/p&gt;&lt;ul&gt;&lt;li&gt;&lt;p&gt;One&lt;/p&gt;&lt;/li&gt;"
               "&lt;li&gt;Two&lt;/li&gt;&lt;/ul&gt;&lt;script&gt;bad()&lt;/script&gt;"
               "&lt;h3&gt;Pay&lt;/h3&gt;&lt;p&gt;$1&amp;nbsp;-&amp;nbsp;2&lt;/p&gt;")
        self.assertEqual(html_to_text(raw), "Intro & more\n\n- One\n- Two\n\nPay\n\n$1 - 2")
        self.assertEqual(html_to_text(""), "")

    def test_title_filter_keeps_student_tech_roles(self):
        f = TitleFilter(CONFIG["include_title"], CONFIG["exclude_title"])
        self.assertTrue(f.keep("Data Engineer"))
        self.assertTrue(f.keep("IT Support Analyst"))
        self.assertFalse(f.keep("Senior Data Engineer"))
        self.assertFalse(f.keep("Account Executive"))
        self.assertFalse(f.keep("Make it happen coordinator"))   # "IT" is case-sensitive
        self.assertFalse(f.keep("Engineering Manager"))           # "engineer" is a whole word only

    def test_boards_file_is_valid(self):
        config = load_boards()
        boards = [b["board"] for b in config["boards"]]
        self.assertTrue(10 <= len(boards) <= 20)
        self.assertEqual(len(boards), len(set(boards)))
        self.assertTrue(all(b["company"] for b in config["boards"]))


class Guards(unittest.TestCase):
    def test_throttle_spaces_requests_one_second_apart(self):
        clock = [100.0]
        slept = []
        t = Throttle(1.0, clock=lambda: clock[0], sleep=lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s)))
        t.wait()
        clock[0] += 0.25
        t.wait()
        self.assertEqual(slept, [0.75])
        clock[0] += 2
        t.wait()
        self.assertEqual(slept, [0.75])

    def test_only_allowlisted_hosts(self):
        with self.assertRaisesRegex(FetchError, "allowlist"):
            get_json("https://example.com/v1/boards/x/jobs")
        with self.assertRaisesRegex(FetchError, "allowlist"):
            get_json("file:///etc/passwd")
        with self.assertRaisesRegex(FetchError, "plain http"):
            get_json("http://boards-api.greenhouse.io/v1/boards/x/jobs")


class FetchTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = fake_greenhouse.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/v1/boards/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        fake_greenhouse.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = PostingStore(Path(self.tmp.name) / "coverage.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_fetch(self, boards=("synthco", "othercorp"), interval=0.0, today="2026-12-09"):
        return fetch(list(boards), config=CONFIG, store=self.store, base_url=self.base,
                     allowed_hosts=LOCAL, throttle=Throttle(interval), today=today, log=lambda *_: None)

    def stored(self) -> dict:
        return {p["posting_id"]: p for p in self.store.load()}

    def test_first_fetch_stores_clean_postings_with_provenance(self):
        result = self.run_fetch()
        self.assertEqual((result["added"], result["updated"], result["removed"], result["errors"]), (4, 0, 0, []))
        self.assertEqual(result["postings"], 4)
        got = self.stored()
        self.assertEqual(sorted(got), ["101", "102", "106", "201"])   # 103 senior, 104 not tech, 105 merged, 107 unsafe URL
        p = got["101"]
        self.assertEqual((p["source_id"], p["board"], p["company"]), ("S1", "synthco", "Synthetic Co"))
        self.assertEqual(p["url"], "https://boards.example.test/jobs/101")
        self.assertEqual(p["fetched_at"], "2026-12-09")
        self.assertEqual(p["location"], "New York, NY; Remote (US)")   # the copy in another city was merged
        self.assertEqual(len(p["content_hash"]), 64)
        self.assertNotIn("<", p["text"])
        self.assertNotIn("alert", p["text"])                          # script content dropped
        self.assertIn("- Airflow", p["text"])
        self.assertEqual(result["boards"]["synthco"]["merged"], 1)
        self.assertEqual(result["boards"]["synthco"]["skipped"], 1)

    def test_passage_ids_link_back_to_the_posting(self):
        self.run_fetch()
        ids = [c.id for c in passages(self.store.load())]
        self.assertIn("s1-synthco-101#1", ids)
        self.assertIn("s1-othercorp-201#1", ids)

    def test_generic_user_agent_and_rate_limit(self):
        self.run_fetch(interval=0.2)
        self.assertEqual(set(fake_greenhouse.STATE["user_agents"]), {USER_AGENT})
        times = [t for t, _ in fake_greenhouse.STATE["calls"]]
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], 0.19)

    def test_fetching_twice_keeps_the_count(self):
        self.run_fetch()
        again = self.run_fetch(today="2026-12-10")
        self.assertEqual((again["added"], again["updated"], again["removed"]), (0, 0, 0))
        self.assertEqual(again["postings"], 4)
        self.assertEqual(self.stored()["101"]["fetched_at"], "2026-12-10")

    def test_closed_postings_are_removed_and_changes_updated(self):
        self.run_fetch()
        board = fake_greenhouse.STATE["boards"]["synthco"]
        board[:] = [j for j in board if j["id"] != 102]
        board[0] = fake_greenhouse.job(101, "Data Engineer", "<p>SYNTHETIC. Now asks for dbt too.</p>")
        result = self.run_fetch()
        # 101 changed; 102 closed; 105 no longer has the same text as 101, so it is its own posting now
        self.assertEqual((result["added"], result["updated"], result["removed"]), (1, 1, 1))
        got = self.stored()
        self.assertNotIn("102", got)
        self.assertIn("dbt", got["101"]["text"])
        self.assertEqual(got["101"]["location"], "New York, NY")
        self.assertEqual(got["105"]["location"], "Remote (US)")

    def test_failed_fetch_never_wipes_stored_postings(self):
        self.run_fetch()
        for failure in ("500", "html", "shape"):
            fake_greenhouse.STATE["fail"] = {"othercorp": failure}
            result = self.run_fetch()
            self.assertEqual(len(result["errors"]), 1, failure)
            self.assertTrue(result["errors"][0].startswith("othercorp:"))
            self.assertIn("201", self.stored(), failure)
        fake_greenhouse.STATE["fail"] = {}
        fake_greenhouse.STATE["boards"]["othercorp"] = []
        result = self.run_fetch()
        self.assertIn("no jobs", result["errors"][0])
        self.assertIn("201", self.stored())

    def test_unknown_and_missing_boards_are_errors(self):
        result = self.run_fetch(boards=("synthco", "notlisted", "missing"))
        self.assertEqual(result["added"], 3)
        self.assertEqual(result["errors"], ["notlisted: not in boards.json", "missing: HTTP 404"])

    def test_each_run_is_logged(self):
        self.run_fetch()
        self.run_fetch()
        with sqlite3.connect(self.store.path) as conn:
            runs = conn.execute("SELECT boards, result FROM fetch_runs").fetchall()
        self.assertEqual(len(runs), 2)
        self.assertEqual(json.loads(runs[0][0]), ["synthco", "othercorp"])
        self.assertEqual(json.loads(runs[1][1])["added"], 0)
        self.assertEqual(self.store.summary()["run"], 2)

    def test_reading_a_missing_store_creates_nothing(self):
        self.assertEqual(self.store.load(), [])
        self.assertEqual(self.store.summary()["postings"], 0)
        self.assertFalse(self.store.path.exists())


class LiveReport(unittest.TestCase):
    """The page's report runs on fetched postings, and on the SYNTHETIC ones when asked."""

    @classmethod
    def setUpClass(cls):
        cls.gh = fake_greenhouse.start()
        cls.tmp = tempfile.TemporaryDirectory()
        store = PostingStore(Path(cls.tmp.name) / "coverage.db")
        fetch(["synthco", "othercorp"], config=CONFIG, store=store,
              base_url=f"http://127.0.0.1:{cls.gh.server_address[1]}/v1/boards/",
              allowed_hosts=LOCAL, throttle=Throttle(0), today="2026-12-09", log=lambda *_: None)
        app.POSTINGS = Postings(load_fixture_postings())
        app.LIVE = app.LiveData(store)
        app.LIVE.refresh()
        cls.server = app.serve(port=0, host="127.0.0.1")
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.gh.shutdown()
        app.LIVE = None
        cls.tmp.cleanup()

    def post(self, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(self.base + "/api/report", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_live_postings_are_the_default(self):
        status, data = self.post({"role": "data engineer", "resume": "Python, SQL"})
        self.assertEqual((status, data["data_kind"]), (200, "live"))
        top = data["postings"][0]
        self.assertEqual((top["posting_id"], top["source_id"]), ("101", "S1"))
        self.assertEqual(top["url"], "https://boards.example.test/jobs/101")
        self.assertTrue(top["pay"]["stated"])

    def test_synthetic_postings_on_request(self):
        status, data = self.post({"role": "junior data engineer", "resume": "", "data": "synthetic"})
        self.assertEqual((status, data["data_kind"]), (200, "synthetic"))
        self.assertIn("SYNTHETIC", data["data"])
        self.assertTrue(all(p["source_id"] == "SYN" for p in data["postings"]))

    def test_bad_data_choice_is_refused(self):
        self.assertEqual(self.post({"role": "x", "resume": "", "data": "everything"})[0], 400)

    def test_health_and_status_count_live_postings(self):
        with urllib.request.urlopen(self.base + "/health", timeout=5) as resp:
            health = json.loads(resp.read())
        self.assertEqual(health["postings"]["live"], 4)
        self.assertEqual(health["postings"]["default"], "live")
        with urllib.request.urlopen(self.base + "/", timeout=5) as resp:
            self.assertNotIn("SYNTHETIC", resp.read().decode())

    def test_no_web_route_fetches(self):
        for method in ("GET", "POST"):
            req = urllib.request.Request(self.base + "/api/fetch", data=b"{}" if method == "POST" else None,
                                         method=method)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 404)

    def test_cli_rejects_unknown_commands(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.main(["serve-everything"]), 2)


if __name__ == "__main__":
    unittest.main()
