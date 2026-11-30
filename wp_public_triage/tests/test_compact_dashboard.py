"""The UI list omits evidence trees; the complete detail/export contract survives."""
import copy
import json
import unittest

from wp_public_triage.dashboard import compact_snapshot, compact_state, site_detail, snapshot, sites_csv
from wp_public_triage.storage import Store
from wp_public_triage.tests import test_dashboard as baseline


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


if __name__ == "__main__":
    unittest.main()
