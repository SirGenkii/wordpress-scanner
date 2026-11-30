"""Cache replay and reports must not materialize retained HTML in bulk."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage import front, qualification
from wp_public_triage.storage import Store, dumps, now


class AnalysisMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        network.start()
        self.addCleanup(network.stop)
        config = {"city": "Lyon", "max_cost_usd": "0.10"}
        self.batch = self.store.create_batch(config, source="import")
        self.other = self.store.create_batch(config, source="import")
        self.agency = self.store.agency("https://agency.example/", "Fixture")

    def observation(self, url, *, batch=None, kind="client", **changes):
        page = {"requested_url": url, "final_url": url, "fetched_at": "2026-01-02T03:04:05+00:00",
                "profile": "direct", "status": 200, "content_type": "text/html", "redirects": [],
                "text": '<meta name="generator" content="WordPress 6.0"><h1>Entreprise de fixture</h1>' + " contenu" * 4000,
                "sha256": "fixture-sha256-" + url}
        page.update(changes)
        with self.store.transaction():
            task = self.store.enqueue(batch or self.batch, self.agency, url, kind)
            self.store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (task,))
            cursor = self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                (task, page["fetched_at"], dumps(page), "{}", "2099-01-01T00:00:00+00:00"))
        return cursor.lastrowid

    @contextmanager
    def bounded_reads(self):
        real_rows, real_one, reads = self.store.rows, self.store.one, []
        def rows(sql, args=()):
            result = real_rows(sql, args)
            self.assertTrue(all("page_json" not in row for row in result), "Retained HTML loaded through Store.rows")
            return result
        def one(sql, args=()):
            if "SELECT page_json FROM observations" in " ".join(sql.split()):
                self.assertIn("WHERE id=?", sql)
                self.assertEqual(len(args), 1)
                reads.append(args[0])
            return real_one(sql, args)
        with patch.object(self.store, "rows", side_effect=rows), patch.object(self.store, "one", side_effect=one):
            yield reads

    def test_front_analysis_loads_only_missing_pages_and_reports_never_read_raw(self):
        first = self.observation("https://first.example/")
        second = self.observation("https://second.example/")
        self.observation("https://path.example/", kind="site_page")
        before = self.store.rows("SELECT * FROM observations ORDER BY id")
        with self.bounded_reads() as reads:
            result = front.analyze_front_batch(self.store, self.batch, stop_after=1)
            self.assertEqual(result["analyses_created"], 1)
            self.assertEqual(reads, [first])
            reads.clear()
            result = front.analyze_front_batch(self.store, self.batch)
            self.assertEqual((result["analyses_created"], result["analyses_reused"]), (1, 1))
            self.assertEqual(reads, [second])
            reads.clear()
            repeated = front.analyze_front_batch(self.store, self.batch)
            report = front.front_report(self.store)
            self.assertEqual((repeated["analyses_created"], repeated["analyses_reused"]), (0, 2))
            self.assertEqual(reads, [])
        self.assertEqual(self.store.rows("SELECT * FROM observations ORDER BY id"), before)
        self.assertEqual([row["observation_id"] for row in report["observations"]], [first, second])
        self.assertEqual(report["observations"][0]["observation_sha256"], "fixture-sha256-https://first.example/")
        self.assertEqual(report["observations"][0]["observed_at"], "2026-01-02T03:04:05+00:00")

    def test_qualification_replay_and_report_use_metadata_only_and_keep_scope(self):
        first = self.observation("https://first.example/")
        second = self.observation("https://second.example/")
        foreign = self.observation("https://foreign.example/", batch=self.other)
        with self.bounded_reads() as reads:
            self.assertEqual(qualification.qualify_batch(self.store, self.batch, stop_after=1)["analyses_created"], 1)
            self.assertEqual(reads, [first]); reads.clear()
            result = qualification.qualify_batch(self.store, self.batch)
            self.assertEqual(result["analyses_created"], 1)
            self.assertEqual(reads, [second]); reads.clear()
            self.assertEqual(qualification.qualify_batch(self.store, self.batch)["analyses_created"], 0)
            report = qualification.qualification_report(self.store, self.batch)
            self.assertEqual(reads, [])
        self.assertEqual([row["observation_id"] for row in report["observations"]], [first, second])
        self.assertEqual(report["observations"][1]["observation_sha256"], "fixture-sha256-https://second.example/")
        self.assertIsNone(self.store.one("SELECT id FROM technical_analyses WHERE observation_id=?", (foreign,)))

    def test_site_page_analysis_is_scoped_resumable_and_does_not_load_reused_html(self):
        first = self.observation("https://site.example/a", kind="site_page")
        second = self.observation("https://site.example/b", kind="site_page")
        foreign = self.observation("https://other.example/", kind="site_page", batch=self.other)
        with self.bounded_reads() as reads:
            result = front.analyze_site_page_fronts(self.store, self.batch, stop_after=1)
            self.assertEqual(result["site_page_observations"], 2)
            self.assertEqual(reads, [first]); reads.clear()
            result = front.analyze_site_page_fronts(self.store, self.batch)
            self.assertEqual((result["analyses_created"], result["analyses_reused"]), (1, 1))
            self.assertEqual(reads, [second]); reads.clear()
            self.assertEqual(front.analyze_site_page_fronts(self.store, self.batch)["analyses_created"], 0)
            self.assertEqual(reads, [])
        self.assertIsNone(self.store.one("SELECT id FROM front_analyses WHERE observation_id=?", (foreign,)))

    def test_expired_refused_and_redirected_pages_keep_the_same_analysis_semantics(self):
        expired = self.observation("https://expired.example/")
        self.observation("https://refused.example/", status=403, error="Accès refusé")
        self.observation("https://redirect.example/", external_redirect=True, final_url="https://elsewhere.example/")
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (expired,))
        expected = {}
        for row in self.store.rows("SELECT o.id observation_id,t.url,o.observed_at,o.raw_expires_at,o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id ORDER BY o.id"):
            page = qualification._page_for_analysis(row)
            expected[row["observation_id"]] = (front.analyze_front(page), qualification.analyze_observation(page))
        with self.bounded_reads():
            front.analyze_front_batch(self.store, self.batch)
            qualification.qualify_batch(self.store, self.batch)
        import json
        for oid, (front_result, technical_result) in expected.items():
            self.assertEqual(json.loads(self.store.one("SELECT result_json FROM front_analyses WHERE observation_id=?", (oid,))["result_json"]), front_result)
            self.assertEqual(json.loads(self.store.one("SELECT result_json FROM technical_analyses WHERE observation_id=?", (oid,))["result_json"]), technical_result)

    def test_failed_analysis_retains_previous_checkpoint_and_resume_reads_only_missing(self):
        first = self.observation("https://first.example/")
        second = self.observation("https://second.example/")
        real = front.analyze_front
        calls = 0
        def interrupted(page):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Fixture interruption")
            return real(page)
        with self.bounded_reads(), patch.object(front, "analyze_front", side_effect=interrupted), self.assertRaises(RuntimeError):
            front.analyze_front_batch(self.store)
        retained = self.store.one("SELECT * FROM front_analyses WHERE observation_id=?", (first,))
        with self.bounded_reads() as reads:
            self.assertEqual(front.analyze_front_batch(self.store)["analyses_created"], 1)
            self.assertEqual(reads, [second])
        self.assertEqual(self.store.one("SELECT * FROM front_analyses WHERE observation_id=?", (first,)), retained)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)


if __name__ == "__main__":
    unittest.main()
