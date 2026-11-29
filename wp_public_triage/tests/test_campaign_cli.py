"""Reprises CLI réelles sur SQLite temporaire, fournisseur strictement simulé."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.campaigns import campaign_configuration, run_campaign
from wp_public_triage.cli import main
from wp_public_triage.dataforseo import DataForSEOClient, ProviderError
from wp_public_triage.growth import latest_growth
from wp_public_triage.pipeline import configuration, run_batch
from wp_public_triage.storage import Store, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeCollector, fixtures


class CampaignClient:
    def __init__(self, items=(), failure=False):
        self.items = list(items)
        self.failure = failure
        self.accounts = self.polls = self.reads = 0
        self.submissions = []
        self.tasks = []
        self.keywords = []

    def account(self):
        self.accounts += 1
        return {"cost_usd": "0", "balance_usd": "1"}

    def submit_search(self, query, *, city):
        self.submissions.append((query, city))
        self.keywords.append(DataForSEOClient._search_payload(query, city, "France", "fr")[0]["keyword"])
        if self.failure:
            raise ProviderError("Soumission interrompue de fixture", indeterminate=True)
        task = "synthetic-task-%s" % len(self.submissions)
        self.tasks.append(task)
        return {"cost_usd": "0.0006", "task_id": task, "state": "submitted"}

    def pending_tasks_ready(self):
        self.polls += 1
        return {"cost_usd": "0", "task_ids": self.tasks}

    def get_search(self, task_id):
        self.reads += 1
        return {"cost_usd": "0", "task_id": task_id, "state": "done", "items": deepcopy(self.items)}


class CampaignCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in CLI campaign tests"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.temp.cleanup()

    def command(self, *args, client=None):
        with patch("wp_public_triage.cli.load_credentials", return_value={"login": "fixture", "password": "fixture"}) as credentials, \
                patch("wp_public_triage.cli.DataForSEOClient", return_value=client) as provider, \
                patch("wp_public_triage.cli.export_batch"), patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            result = main(["--db", str(self.path), *args])
        return result, credentials, provider

    def test_city_json_whitespace_unicode_and_order_resume_the_same_campaign(self):
        client = CampaignClient()
        args = ("discover-wp", "--cities", "Grenoble", "Saint-Étienne", "Annecy")
        result, _, _ = self.command(*args, client=client)
        self.assertEqual(result, 0)
        expected_cities = ["Annecy", "Grenoble", "Saint-Étienne"]
        expected_queries = ["agence WordPress " + city for city in expected_cities]
        self.assertEqual(client.submissions, list(zip(expected_queries, expected_cities)))
        self.assertEqual(client.keywords, expected_queries)
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)
            row = store.one("SELECT id,config_json FROM batches")
            self.assertIn('["Annecy", "Grenoble", "Saint-Étienne"]', row["config_json"])
            first_id = row["id"]
            totals = store.api_totals()
        # Stored JSON uses spaces; SQLite json_extract minifies arrays. The
        # normalized query binding must match it without escaping accented cities.
        result, _, _ = self.command("discover-wp", "--cities", " Annecy ", "Grenoble", "Saint-Étienne", client=client)
        self.assertEqual(result, 0)
        with Store(self.path) as store:
            self.assertEqual(store.one("SELECT id FROM batches")["id"], first_id)
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)
            self.assertEqual(store.api_totals(), totals)
        self.assertEqual(len(client.submissions), 3)
        self.assertEqual((client.accounts, client.polls, client.reads), (1, 1, 3))
        result, _, _ = self.command(*args, "--new", client=client)
        self.assertEqual(result, 0)
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 2)
            self.assertEqual(store.api_totals()["committed_microusd"], 3600)
            self.assertEqual({json.loads(row["config_json"])["max_api_calls"] for row in store.rows("SELECT config_json FROM batches")}, {100})

    def test_indeterminate_submission_is_never_posted_again_by_implicit_resume(self):
        client = CampaignClient(failure=True)
        args = ("discover-wp", "--cities", "Grenoble")
        self.assertEqual(self.command(*args, client=client)[0], 2)
        with Store(self.path) as store:
            batch_id = store.one("SELECT id FROM batches")["id"]
            totals = store.api_totals()
            self.assertEqual(store.one("SELECT state FROM api_calls WHERE operation='search_submit'")["state"], "indeterminate")
        self.assertEqual(self.command(*args, client=client)[0], 2)
        self.assertEqual(self.command("resume", batch_id, client=client)[0], 2)
        self.assertEqual(len(client.submissions), 1)
        self.assertEqual(client.accounts, 1)
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)
            self.assertEqual(store.api_totals(), totals)
            self.assertEqual(totals["committed_microusd"], 600)

    def test_implicit_campaign_resume_cannot_change_the_financial_cap(self):
        client = CampaignClient()
        args = ("discover-wp", "--cities", "Grenoble")
        self.assertEqual(self.command(*args, client=client)[0], 0)
        result, credentials, provider = self.command(*args, "--max-cost-usd", "0.09", client=client)
        self.assertEqual(result, 2)
        credentials.assert_not_called()
        provider.assert_not_called()
        self.assertEqual(len(client.submissions), 1)
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)

    def test_grow_reuses_latest_child_and_never_reads_api_credentials(self):
        pages = fixtures()
        for page in pages.values():
            page["fetched_at"] = now()
        with Store(self.path) as store:
            parent = store.create_batch(configuration(), source="import")
            store.add_discovery(parent, "import", "owner-fixture", {"url": AGENCY_A})
            run_batch(store, parent, collector=FakeCollector(pages), progress=lambda _: None)
        result, credentials, provider = self.command("grow", parent)
        self.assertEqual(result, 0)
        credentials.assert_not_called()
        provider.assert_not_called()
        with Store(self.path) as store:
            first = latest_growth(store, parent)
            counts = {name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"] for name in ("batches", "observations", "claims", "task_edges")}
        self.assertEqual(self.command("grow", parent)[0], 0)
        with Store(self.path) as store:
            self.assertEqual(latest_growth(store, parent), first)
            self.assertEqual({name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"] for name in counts}, counts)
        self.assertEqual(self.command("grow", parent, "--new")[0], 0)
        with Store(self.path) as store:
            second = latest_growth(store, parent)
            self.assertNotEqual(second, first)
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 3)
            counts = {name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"] for name in counts}
        self.assertEqual(self.command("grow", parent)[0], 0)
        with Store(self.path) as store:
            self.assertEqual(latest_growth(store, parent), second)
            self.assertEqual({name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"] for name in counts}, counts)
            self.assertEqual(store.api_totals()["calls"], 0)

    def test_campaign_summary_contains_the_qualification_just_created(self):
        client = CampaignClient(items=[{"url": AGENCY_A, "title": "Agence WordPress"}])
        with Store(self.path) as store:
            config = {**campaign_configuration(["Grenoble"]), "poll_seconds": 0}
            batch = store.create_batch(config)
            result = run_campaign(store, batch, client, collector=FakeCollector(fixtures()), progress=lambda _: None)
            self.assertEqual(result["qualification"]["analyses"], 2)
            self.assertEqual(result["qualification_run"]["analyses_created"], 2)

    def test_proven_growth_entry_requires_new_and_resume_keeps_the_chosen_policy(self):
        pages = fixtures()
        for page in pages.values():
            page["fetched_at"] = now()
        with Store(self.path) as store:
            parent = store.create_batch(configuration(), source="import")
            store.add_discovery(parent, "import", "owner-fixture", {"url": AGENCY_A})
            run_batch(store, parent, collector=FakeCollector(pages), progress=lambda _: None)
        result, credentials, provider = self.command("grow", parent, "--entry-policy", "proven_reference_urls")
        self.assertEqual(result, 2)
        credentials.assert_not_called()
        provider.assert_not_called()
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)
        self.assertEqual(self.command("grow", parent, "--new", "--entry-policy", "proven_reference_urls")[0], 0)
        with Store(self.path) as store:
            batch = latest_growth(store, parent)
            self.assertEqual(store.batch(batch)["config"]["entry_policy"], "proven_reference_urls")
            observations = store.one("SELECT COUNT(*) AS n FROM observations")["n"]
        self.assertEqual(self.command("grow", parent)[0], 0)
        self.assertEqual(self.command("resume", batch)[0], 0)
        with Store(self.path) as store:
            self.assertEqual(latest_growth(store, parent), batch)
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 2)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM observations")["n"], observations)
            self.assertEqual(store.batch(batch)["config"]["entry_policy"], "proven_reference_urls")
            self.assertEqual(store.api_totals()["calls"], 0)

    def test_growth_completion_policy_requires_new_and_survives_resume(self):
        pages = fixtures()
        for page in pages.values():
            page["fetched_at"] = now()
        with Store(self.path) as store:
            parent = store.create_batch(configuration(), source="import")
            store.add_discovery(parent, "import", "owner-fixture", {"url": AGENCY_A})
            run_batch(store, parent, collector=FakeCollector(pages), progress=lambda _: None)
        for options in (("--completion-policy", "stop_at_client_quota"), ("--client-quota", "2")):
            result, credentials, provider = self.command("grow", parent, *options)
            self.assertEqual(result, 2)
            credentials.assert_not_called()
            provider.assert_not_called()
        with Store(self.path) as store:
            self.assertEqual(len(store.rows("SELECT * FROM batches")), 1)
        self.assertEqual(self.command("grow", parent, "--new", "--completion-policy", "stop_at_client_quota", "--client-quota", "2")[0], 0)
        with Store(self.path) as store:
            batch = latest_growth(store, parent)
            counts = {name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"]
                      for name in ("batches", "observations", "http_calls", "claims")}
            self.assertEqual(store.batch(batch)["config"]["completion_policy"], "stop_at_client_quota")
            self.assertEqual(store.batch(batch)["config"]["max_clients_per_batch"], 2)
        self.assertEqual(self.command("grow", parent)[0], 0)
        self.assertEqual(self.command("resume", batch)[0], 0)
        self.assertEqual(self.command("grow", parent, "--completion-policy", "collect_backlog")[0], 2)
        self.assertEqual(self.command("grow", parent, "--client-quota", "3")[0], 2)
        with Store(self.path) as store:
            self.assertEqual({name: store.one("SELECT COUNT(*) AS n FROM " + name)["n"] for name in counts}, counts)
            self.assertEqual(store.batch(batch)["config"]["completion_policy"], "stop_at_client_quota")
            self.assertEqual(store.batch(batch)["config"]["max_clients_per_batch"], 2)
            self.assertEqual(store.api_totals()["calls"], 0)


if __name__ == "__main__":
    unittest.main()
