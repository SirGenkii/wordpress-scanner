"""Régressions des frontières persistantes, distinctes des fixtures d'extraction."""
import json
import io
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from wp_public_triage.cli import runner_lock, main
from wp_public_triage.dataforseo import Credentials, DataForSEOClient, ProviderError
from wp_public_triage.pipeline import configuration, seed_agencies, record_page, run_batch
from wp_public_triage.storage import Store, site_key


class PersistentLimitsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.batch = self.store.create_batch(configuration(), source="import")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_search_landing_pages_do_not_bypass_agency_page_limit(self):
        for index in range(30):
            self.store.add_discovery(self.batch, "import", "fixture", {"url": "https://agency.example/landing-%d" % index})
        seed_agencies(self.store, self.batch)
        self.assertEqual(len(self.store.rows("SELECT * FROM tasks")), 1)
        self.assertEqual(len(self.store.rows("SELECT * FROM task_edges")), 30)

    def test_site_identity_normalizes_only_safe_syntax_not_unproven_aliases(self):
        self.assertEqual(site_key("https://CLIENT.example.:443/a?x=1#ref"), site_key("https://client.example/b"))
        self.assertNotEqual(site_key("https://www.client.example"), site_key("https://client.example"))
        self.assertNotEqual(site_key("https://sites.google.com/view/shop-a/a"), site_key("https://sites.google.com/view/shop-b/b"))

    def test_abrupt_stop_does_not_reset_elapsed_time(self):
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET elapsed_seconds=2,active_started_at=? WHERE id=?", (time.time() - 610, self.batch))
        collector = unittest.mock.Mock()
        summary = run_batch(self.store, self.batch, collector=collector, progress=lambda _: None)
        self.assertEqual(summary["batch"]["state"], "limited")
        self.assertGreaterEqual(summary["batch"]["elapsed_seconds"], 600)
        collector.assert_not_called()

    def test_runner_lock_rejects_another_executor(self):
        with runner_lock(self.path):
            with self.assertRaises(ValueError):
                with runner_lock(self.path):
                    self.fail("Deux exécuteurs ont acquis le même verrou")

    def test_existing_pilot_never_ignores_a_different_cost_ceiling(self):
        self.store.create_batch(configuration(), source="dataforseo")
        with patch("wp_public_triage.cli.DataForSEOClient") as client, patch("sys.stderr", new_callable=io.StringIO) as stderr:
            result = main(["--db", str(self.path), "pilot", "--max-cost-usd", "0.005"])
        self.assertEqual(result, 2)
        self.assertIn("autre plafond", stderr.getvalue())
        client.assert_not_called()
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_http_refusal_exposes_numeric_diagnostic_without_echoed_secrets(self):
        client = DataForSEOClient(Credentials("fixture-user", "fixture-secret"))
        body = json.dumps({"status_code": 40104, "status_message": "fixture-secret"}).encode()
        with patch("wp_public_triage.dataforseo._http_request", return_value=(403, body)):
            with self.assertRaises(ProviderError) as raised:
                client.search("agence WordPress Lyon")
        message = str(raised.exception)
        self.assertIn("HTTP 403", message)
        self.assertIn("40104", message)
        self.assertNotIn("fixture-secret", message)

    def test_extractor_limit_is_partial_and_does_not_enqueue_more_pages(self):
        with self.store.transaction():
            agency = self.store.agency("https://agency.example/", "Agence")
            task_id = self.store.enqueue(self.batch, agency, "https://agency.example/", "agency")
        task = self.store.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        page = {"status": 200, "requested_url": task["url"], "final_url": task["url"], "text": "fixture", "redirects": []}
        extraction = {"coverage": {"limits_reached": ["links"]}, "references": [],
                      "internal_links": [{"url": "https://agency.example/realisations", "role": "portfolio"}]}
        with patch("wp_public_triage.pipeline.extract_page", return_value=extraction):
            record_page(self.store, task, page)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE id=?", (task_id,))["state"], "partial")
        self.assertEqual(len(self.store.rows("SELECT * FROM tasks")), 1)

    def test_raw_retention_removes_body_and_preserves_evidence(self):
        with self.store.transaction():
            agency = self.store.agency("https://agency.example/", "Agence")
            task_id = self.store.enqueue(self.batch, agency, "https://agency.example/", "agency")
            self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                  (task_id, "2020-01-01", json.dumps({"text": "raw", "sha256": "proof"}), json.dumps({"wordpress_evidence": [{"excerpt": "Notre offre WordPress"}]}), "2020-02-01"))
        self.store.purge_raw()
        row = self.store.one("SELECT page_json,extraction_json FROM observations")
        self.assertNotIn("text", json.loads(row["page_json"]))
        self.assertEqual(json.loads(row["page_json"])["sha256"], "proof")
        self.assertEqual(len(json.loads(row["extraction_json"])["wordpress_evidence"]), 1)


if __name__ == "__main__":
    unittest.main()
