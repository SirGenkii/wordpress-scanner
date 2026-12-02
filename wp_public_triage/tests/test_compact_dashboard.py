"""The UI list omits evidence trees; the complete detail/export contract survives."""
import copy
import json
import unittest
from unittest.mock import patch

from wp_public_triage.dashboard import compact_snapshot, compact_state, site_detail, snapshot, sites_csv
from wp_public_triage.storage import Store, dumps
from wp_public_triage.tests import test_dashboard as baseline
from wp_public_triage.tests import test_corpus as corpus_fixture
from wp_public_triage.tests import test_paths as path_fixture


class CompactProjectionTests(unittest.TestCase):
    def test_large_evidence_trees_are_omitted_without_changing_list_facts(self):
        evidence = {"source": "x" * 500_000}
        site = {"site_id": 7, "site": "https://client.example/", "title": "Client",
                "observed_at": "2026-11-30T12:00:00Z", "reference_state": "ambiguous",
                "human_decision": "mixed", "sources": ["https://agency.example/reference/"],
                "agency_ids": [3], "agency_names": ["Agence"], "hunt_qualified": False,
                "cms": {"name": None, "state": "unknown", "evidence": evidence},
                "public_state": {"state": "blocked", "coverage": "partial"},
                "lists": [{"id": 2, "name": "À examiner"}],
                "wordpress_history": {"current": False, "state": "detected", "observed_at": "2026-11-29T12:00:00Z",
                                      "observations": [{"observation_id": 9, "evidence": evidence}]},
                "front": {"triage": {"state": "unknown"}, "result": evidence, "history": [evidence]},
                "paths": {"triage": {"state": "needs_review"}, "pages": [evidence]},
                "browser": {"result": {"triage": {"state": "no_signal"}, "findings": [evidence]}, "capture": evidence},
                "business": {"qualification": {"name": "Entreprise", "location_state": "unknown", "evidence": evidence}},
                "provenances": [evidence], "technical_observations": [evidence]}
        original = {"sites": [site], "batch": {"id": "all", "config": {"private_deep_tree": evidence}},
                    "batches": [], "lists": [], "refreshes": [], "revision": "revision", "hunt": None}
        saved = copy.deepcopy(original)
        compact = compact_state(original)
        row = compact["sites"][0]
        for key in ("site_id", "site", "title", "observed_at", "reference_state", "human_decision",
                    "sources", "agency_ids", "agency_names", "hunt_qualified", "public_state", "lists"):
            self.assertEqual(row[key], site[key])
        self.assertEqual(row["cms"], {"name": None, "state": "unknown"})
        self.assertEqual(row["front"]["triage"], site["front"]["triage"])
        self.assertEqual(row["paths"]["triage"], site["paths"]["triage"])
        self.assertEqual(row["browser"]["result"]["triage"], site["browser"]["result"]["triage"])
        self.assertEqual(row["wordpress_history"]["observation_count"], 1)
        self.assertEqual(row["wordpress_history"]["observed_at"], site["wordpress_history"]["observed_at"])
        self.assertLess(len(json.dumps(compact)), 2500)
        self.assertEqual(original, saved)
        self.assertNotIn("technical_observations", row)
        self.assertNotIn("provenances", row)


class CompactHTTPTests(unittest.TestCase):
    setUp = baseline.DashboardTests.setUp
    tearDown = baseline.DashboardTests.tearDown
    metrics = baseline.DashboardTests.metrics
    request = baseline.DashboardTests.request

    def test_full_snapshot_csv_and_site_detail_keep_their_complete_contract(self):
        with Store(self.path, readonly=True) as store:
            before = site_detail(store, self.batch, self.site)
            for selected_batch in (self.batch, "all"):
                full = snapshot(store, selected_batch)
                csv_before = sites_csv(full)
                compact = compact_snapshot(store, selected_batch)
                self.assertEqual(compact, compact_state(full))
                self.assertEqual(compact["revision"], full["revision"])
                self.assertEqual([s["site_id"] for s in compact["sites"]], [s["site_id"] for s in full["sites"]])
                for row, source in zip(compact["sites"], full["sites"]):
                    for key in ("sources", "human_decision", "reference_state", "observed_at", "agency_ids"):
                        self.assertEqual(row.get(key), source.get(key))
                    self.assertEqual(bool(row["wordpress_history"]["observation_count"]),
                                     bool(source["wordpress_history"]["observations"]))
                    self.assertEqual(row["cms"].get("state"), source["cms"].get("state"))
                    self.assertNotIn("technical_observations", row)
                self.assertEqual(sites_csv(full), csv_before)
                self.assertNotIn("view", full)
            self.assertEqual(site_detail(store, self.batch, self.site), before)
            self.assertEqual(self.metrics(store), self.counts)

    def test_compact_http_is_explicit_and_preserves_session_and_detail(self):
        status, full, _ = self.request(f"/api/state?batch={self.batch}")
        self.assertEqual(status, 200)
        status, compact, _ = self.request(f"/api/state?batch={self.batch}&view=compact")
        self.assertEqual(status, 200)
        self.assertEqual(compact["view"], "compact")
        self.assertEqual(compact["csrf_token"], full["csrf_token"])
        self.assertEqual(compact["busy"], full["busy"])
        self.assertEqual(compact["sites"][0]["site_id"], full["sites"][0]["site_id"])
        self.assertIn("technical_observations", full["sites"][0])
        self.assertNotIn("technical_observations", compact["sites"][0])
        status, detail, _ = self.request(f"/api/site?batch={self.batch}&id={self.site}")
        self.assertEqual(status, 200)
        self.assertIn("technical_observations", detail)
        self.assertIn("relations", detail)


class CompactCachedEvidenceTests(unittest.TestCase):
    setUp = corpus_fixture.CorpusTests.setUp
    tearDown = corpus_fixture.CorpusTests.tearDown
    batch = corpus_fixture.CorpusTests.batch
    agency = corpus_fixture.CorpusTests.agency
    observation = corpus_fixture.CorpusTests.observation
    reference = corpus_fixture.CorpusTests.reference
    analysis = corpus_fixture.CorpusTests.analysis

    def test_cache_origin_and_current_front_asset_projection_remain_identical(self):
        from wp_public_triage.front_analysis import FRONT_ANALYZER_VERSION
        from wp_public_triage.review import add_to_list, create_list, add_note
        url = corpus_fixture.CLIENT
        date = corpus_fixture.EARLY
        first, second = self.batch(), self.batch()
        agency = self.agency()
        relation = self.reference(first, agency)
        origin = self.observation(first, agency, url)
        self.analysis(origin)
        copied = self.observation(second, agency, url)
        site_id = self.store.one("SELECT site_id FROM relations WHERE id=?", (relation,))["site_id"]
        with self.store.transaction():
            raw = json.loads(self.store.one("SELECT page_json FROM observations WHERE id=?", (copied,))["page_json"])
            raw["reused_observation_id"] = origin
            self.store.db.execute("UPDATE observations SET page_json=? WHERE id=?", (dumps(raw), copied))
            self.store.db.execute("INSERT INTO front_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                  (origin, FRONT_ANALYZER_VERSION, date, dumps({"triage": {"state": "no_signal"}})))
            asset_url = url + "fixture.css"
            asset_task = self.store.enqueue(first, agency, asset_url, "front_asset")
            self.store.db.execute("""INSERT INTO front_assets(observation_id,asset_task_id,kind,source_url,locator,url,result_json)
                                     VALUES (?,?,?,?,?,?,?)""",
                                  (origin, asset_task, "stylesheet", url, "fixture", asset_url,
                                   dumps({"triage": {"state": "needs_review"}})))
        self.store.review(relation, "accepted", "Fixture")
        list_id = create_list(self.store, "Fixture")["id"]
        add_to_list(self.store, list_id, site_id)
        add_note(self.store, site_id, "Note fixture")
        with Store(self.store.path, readonly=True) as read_store:
            full = snapshot(read_store, "all")
            expected = compact_state(full)
            row = expected["sites"][0]
            self.assertEqual(row["observation_id"], origin)
            self.assertEqual(row["front"]["triage"]["state"], "needs_review")
            trace = []
            read_store.db.set_trace_callback(trace.append)
            try:
                compact = compact_snapshot(read_store, "all")
            finally:
                read_store.db.set_trace_callback(None)
            self.assertEqual(compact, expected)
            # The only raw JSON reads resolve the explicit cache copy and its
            # origin. A list read must not scan the bodies of all other sites.
            raw_reads = [query for query in trace if "page_json" in query]
            self.assertEqual(len(raw_reads), 2)
            self.assertTrue(all("WHERE id=" in query for query in raw_reads))


class CompactPathEvidenceTests(unittest.TestCase):
    setUp = path_fixture.PathCheckTests.setUp
    tearDown = path_fixture.PathCheckTests.tearDown
    collector = path_fixture.PathCheckTests.collector
    run_check = path_fixture.PathCheckTests.run_check

    def test_latest_explicit_paths_project_without_reading_path_page_bodies(self):
        from wp_public_triage.paths import create_path_check
        from wp_public_triage.qualification import qualify_batch
        qualify_batch(self.store, self.parent)
        batch = create_path_check(self.store, "all", [self.site_id])
        self.run_check(batch)
        with Store(self.store.path, readonly=True) as read_store:
            full = snapshot(read_store, "all")
            expected = compact_state(full)
            row = expected["sites"][0]
            self.assertEqual(row["paths"]["triage"]["state"], "needs_review")
            trace = []
            read_store.db.set_trace_callback(trace.append)
            try:
                with patch("wp_public_triage.paths.path_report", side_effect=AssertionError("Full path report in compact read")):
                    self.assertEqual(compact_snapshot(read_store, "all"), expected)
            finally:
                read_store.db.set_trace_callback(None)
            self.assertFalse(any("page_json" in query for query in trace))


if __name__ == "__main__":
    unittest.main()
