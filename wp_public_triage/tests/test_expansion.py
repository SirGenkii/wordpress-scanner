"""Extensions synthétiques : nouvelles pages, preuves historiques et aucun appel API."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.cli import main, parser
from wp_public_triage.pipeline import configuration, extend_batch, run_batch
from wp_public_triage.storage import BudgetExceeded, Store, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, CONTACT, SHOP, FakeClient, FakeCollector, fixtures, html_page


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in extension tests"))
        self.network.start()
        self.pages = fixtures()
        for page in self.pages.values():
            page["fetched_at"] = now()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def parent(self, **limits):
        config = {**configuration(), "queries": ["agence WordPress Lyon"], **limits}
        return self.store.create_batch(config)

    def run_fixture(self, batch, collector, **options):
        return run_batch(self.store, batch, collector=collector, progress=lambda _: None, **options)

    def observations(self, batch):
        return self.store.rows("SELECT o.*,t.url FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? ORDER BY o.id", (batch,))

    def test_extension_reaches_deferred_projects_and_clients_without_search_or_credentials(self):
        parent = self.parent(max_pages_per_agency=2)
        first = FakeCollector(self.pages)
        self.run_fixture(parent, first, client=FakeClient())
        self.assertEqual(first.calls, [AGENCY_A, AGENCY_A + "realisations/"])
        totals = self.store.api_totals()
        extended = extend_batch(self.store, parent)
        collector = FakeCollector(self.pages)
        with patch("wp_public_triage.pipeline.discover_agencies", side_effect=AssertionError("No API for extensions")):
            summary = self.run_fixture(extended, collector)
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertEqual(collector.calls, [AGENCY_A + "realisations/acme/", SHOP, CONTACT])
        self.assertEqual(self.store.api_totals(), totals)
        config = self.store.batch(extended)["config"]
        self.assertEqual(config["parent_batch_id"], parent)
        self.assertEqual(config["geography_policy"], "search_relevance")
        self.assertEqual(config["max_clients_per_agency"], 12)
        self.assertEqual(config["cache_max_age_hours"], 48)

    def test_discoveries_dates_api_links_and_cached_retention_survive_several_extensions(self):
        parent = self.parent(max_pages_per_agency=2)
        self.run_fixture(parent, FakeCollector(self.pages), client=FakeClient())
        original = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (parent,))
        first_observations = {row["url"]: row for row in self.observations(parent)}
        second = extend_batch(self.store, parent)
        self.run_fixture(second, FakeCollector(self.pages))
        third = extend_batch(self.store, second)
        collector = FakeCollector({})
        self.run_fixture(third, collector)
        self.assertEqual(collector.calls, [])
        for batch in (second, third):
            copied = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
            for key in ("api_call_id", "source", "query", "observed_at", "url", "data_json"):
                self.assertEqual(copied[key], original[key])
            lineage = self.store.batch(batch)["config"]["parent_discovery_ids"]
            self.assertIn(str(copied["id"]), lineage)
            for observation in self.observations(batch):
                page = json.loads(observation["page_json"])
                self.assertEqual(observation["observed_at"], page["fetched_at"])
                if observation["url"] in first_observations:
                    initial = first_observations[observation["url"]]
                    self.assertEqual(observation["observed_at"], initial["observed_at"])
                    self.assertEqual(observation["raw_expires_at"], initial["raw_expires_at"])
                    self.assertTrue(page["reused_observation_id"])

    def test_recent_refusal_is_preserved_without_automatic_retry(self):
        parent = self.parent()
        previous_day = (datetime.now(timezone.utc) - timedelta(hours=27)).isoformat()
        blocked = html_page(AGENCY_A, "Accès interdit", status=403, fetched_at=previous_day, error="Refus HTTP 403")
        self.run_fixture(parent, FakeCollector({AGENCY_A: blocked}), client=FakeClient())
        extended = extend_batch(self.store, parent)
        collector = FakeCollector({})
        self.run_fixture(extended, collector)
        self.assertEqual(collector.calls, [])
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (extended,))
        self.assertEqual(task["state"], "blocked")
        self.assertEqual(task["error"], "Refus HTTP 403")
        page = json.loads(self.observations(extended)[0]["page_json"])
        self.assertEqual(page["fetched_at"], blocked["fetched_at"])
        self.assertTrue(page["reused_observation_id"])

    def test_expired_collection_is_fetched_again_instead_of_redated(self):
        parent = self.parent(max_pages_per_agency=1)
        stale = deepcopy(self.pages[AGENCY_A])
        stale["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.run_fixture(parent, FakeCollector({AGENCY_A: stale}), client=FakeClient())
        extended = extend_batch(self.store, parent, max_pages_per_agency=1)
        collector = FakeCollector({AGENCY_A: self.pages[AGENCY_A]})
        self.run_fixture(extended, collector)
        self.assertEqual(collector.calls, [AGENCY_A])
        self.assertNotIn("reused_observation_id", json.loads(self.observations(extended)[0]["page_json"]))
        self.assertEqual(self.observations(parent)[0]["observed_at"], stale["fetched_at"])

    def test_cache_reextracts_for_current_role_and_does_not_overwrite_human_review(self):
        parent = self.parent()
        self.run_fixture(parent, FakeCollector(self.pages), client=FakeClient())
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "rejected", "Le propriétaire exclut cette relation")
        reviewed = self.store.rows("SELECT * FROM reviews")
        extended = extend_batch(self.store, parent)
        self.run_fixture(extended, FakeCollector({}))
        self.assertEqual(self.store.rows("SELECT * FROM reviews"), reviewed)
        self.assertGreater(len(self.store.rows("SELECT * FROM claims WHERE relation_id=?", (relation["id"],))), 1)
        # Même HTML et URL, autre rôle : ne jamais réutiliser l'extraction de l'agence.
        role_batch = self.store.create_batch(configuration(), source="import")
        agency = self.store.one("SELECT id FROM organizations")
        with self.store.transaction():
            task_id = self.store.enqueue(role_batch, agency["id"], AGENCY_A, "project")
        with patch("wp_public_triage.pipeline.extract_page", return_value={"references": [], "internal_links": []}) as extractor:
            self.run_fixture(role_batch, FakeCollector({}))
        self.assertEqual(extractor.call_args.kwargs["role"], "project")
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE id=?", (task_id,))["state"], "done")

    def test_extension_does_not_reset_global_api_limit(self):
        parent = self.parent(max_pages_per_agency=1)
        self.run_fixture(parent, FakeCollector({AGENCY_A: self.pages[AGENCY_A]}), client=FakeClient())
        for index in range(18):
            call, fresh = self.store.reserve_api(parent, "fixture", str(index), "0")
            self.assertTrue(fresh)
            self.store.finish_api(call["id"], result={"cost_usd": "0"})
        totals = self.store.api_totals()
        self.assertEqual(totals["calls"], 20)
        extended = extend_batch(self.store, parent, max_pages_per_agency=1)
        self.run_fixture(extended, FakeCollector({}))
        self.assertEqual(self.store.api_totals(), totals)
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(extended, "search", "new query", "0.002")

    def test_client_limit_is_independent_and_references_run_before_qualification(self):
        parent = self.parent(max_projects_per_agency=1, max_clients_per_agency=2)
        pages = deepcopy(self.pages)
        pages[AGENCY_A]["text"] += '<a href="/contact/">Contact</a>'
        contact = AGENCY_A + "contact/"
        pages[contact] = html_page(contact, "<h1>Contact de l'agence</h1>", fetched_at=now())
        collector = FakeCollector(pages)
        self.run_fixture(parent, collector, client=FakeClient())
        tasks = self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='client'", (parent,))
        self.assertEqual(len(tasks), 2)
        self.assertGreater(collector.calls.index(contact), collector.calls.index(SHOP))
        self.assertGreater(collector.calls.index(contact), collector.calls.index(CONTACT))

    def test_cli_extension_never_constructs_api_client_or_loads_credentials(self):
        parent = self.parent(max_pages_per_agency=1)
        self.run_fixture(parent, FakeCollector({AGENCY_A: self.pages[AGENCY_A]}), client=FakeClient())
        def local_run(store, batch_id, **options):
            self.assertIsNone(options["client"])
            return run_batch(store, batch_id, collector=FakeCollector({}), progress=lambda _: None)
        with patch("wp_public_triage.cli.load_credentials") as credentials, patch("wp_public_triage.cli.DataForSEOClient") as client, patch("wp_public_triage.cli.run_batch", side_effect=local_run), patch("wp_public_triage.cli.export_batch"), patch("sys.stdout", new_callable=io.StringIO):
            result = main(["--db", str(self.path), "extend", parent, "--max-pages-per-agency", "1"])
        self.assertEqual(result, 0)
        credentials.assert_not_called()
        client.assert_not_called()
        self.assertEqual(parser().parse_args(["extend", parent]).max_clients_per_agency, 12)

    def test_invalid_limits_or_empty_parent_do_not_create_batch(self):
        parent = self.parent()
        with self.assertRaises(ValueError):
            extend_batch(self.store, parent)
        self.store.add_discovery(parent, "import", "fixture", {"url": AGENCY_A})
        for limits in ({"max_depth": 4}, {"max_clients_per_agency": 0}, {"max_seconds": 601}, {"max_gets": True}, {"unsupported": 1}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                extend_batch(self.store, parent, **limits)
        self.assertEqual(len(self.store.rows("SELECT * FROM batches")), 1)


if __name__ == "__main__":
    unittest.main()
