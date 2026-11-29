"""Search relevance admits non-local agencies without inventing local addresses."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from wp_public_triage.exporting import export_batch
from wp_public_triage.pipeline import configuration, extend_batch, run_batch
from wp_public_triage.storage import Store, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeClient, FakeCollector, fixtures


class GeographyPolicyTests(unittest.TestCase):
    def test_new_batches_default_to_requested_policy_without_rewriting_legacy(self):
        self.assertEqual(configuration()["geography_policy"], "search_relevance")
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            legacy = configuration()
            legacy.pop("geography_policy")
            batch = store.create_batch(legacy, source="import")
            self.assertEqual(store.summary(batch)["acceptance"]["geography_policy"], "observed_address")
            self.assertNotIn("geography_policy", store.batch(batch)["config"])

    def test_extension_keeps_original_search_proof_for_reviewed_reference(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            pages = fixtures()
            for page in pages.values():
                page["fetched_at"] = now()
            pages[AGENCY_A]["text"] = pages[AGENCY_A]["text"].replace(
                "12 rue des Érables, 69002 Lyon", "12 rue des Érables, 75002 Paris")
            parent = store.create_batch(configuration())
            run_batch(store, parent, client=FakeClient(), collector=FakeCollector(pages), progress=lambda _: None)
            relation = store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
            store.review(relation["id"], "accepted", "Validation synthétique de la preuve")
            totals = store.api_totals()
            extended = extend_batch(store, parent)
            summary = run_batch(store, extended, collector=FakeCollector({}), progress=lambda _: None)
            self.assertTrue(summary["acceptance"]["met"])
            self.assertEqual(summary["acceptance"]["reviewed_sites"], 1)
            self.assertEqual(summary["agencies_with_address"], 0)
            self.assertEqual(store.api_totals(), totals)
            self.assertFalse(store.one("SELECT id FROM api_calls WHERE batch_id=?", (extended,)))

    def test_search_relevance_keeps_unknown_local_address_and_human_review(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            pages = fixtures()
            pages[AGENCY_A]["text"] = pages[AGENCY_A]["text"].replace(
                "12 rue des Érables, 69002 Lyon", "12 rue des Érables, 75002 Paris")
            for policy, expected in (("observed_address", 0), ("search_relevance", 1)):
                with self.subTest(policy=policy):
                    config = {**configuration(), "geography_policy": policy}
                    batch = store.create_batch(config)
                    summary = run_batch(store, batch, client=FakeClient(),
                                        collector=FakeCollector(pages), progress=lambda _: None)
                    self.assertEqual(summary["agencies_with_wordpress_offering"], 1)
                    self.assertEqual(summary["agencies_with_address"], 0)
                    self.assertEqual(summary["acceptance"]["qualified_agencies"], expected)
                    self.assertEqual(summary["acceptance"]["reviewed_sites"], 0)
                    self.assertFalse(summary["acceptance"]["met"])
                    output = Path(directory) / batch
                    export_batch(store, batch, output)
                    with (output / "agencies.csv").open(encoding="utf-8-sig", newline="") as stream:
                        agency = next(csv.DictReader(stream))
                    self.assertEqual(agency["politique_geographique"], policy)
                    self.assertEqual(agency["zone_recherche"], "Lyon")
                    self.assertEqual(agency["implantation_zone_recherche"], "unconfirmed")
                    report = json.loads((output / "corpus.json").read_text())
                    self.assertEqual(report["agencies"][0]["location_state"], "unconfirmed")
                    self.assertEqual(store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)


if __name__ == "__main__":
    unittest.main()
