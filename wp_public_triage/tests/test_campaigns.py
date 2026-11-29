import tempfile
from pathlib import Path
import unittest

from wp_public_triage.campaigns import campaign_configuration, run_campaign
from wp_public_triage.storage import Store, BudgetExceeded
from wp_public_triage.pipeline import configuration
from wp_public_triage.tests.test_business import BusinessClient
from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeCollector, fixtures


class CampaignTests(unittest.TestCase):
    def test_partial_standard_results_resume_without_reposting_paid_tasks_and_skip_directories(self):
        class PartialClient:
            def __init__(self):
                self.submissions, self.tasks, self.reads = [], [], []
                self.accounts = self.polls = 0
                self.resumed = False

            def account(self):
                self.accounts += 1
                return {"cost_usd": "0", "balance_usd": "1"}

            def submit_search(self, query, *, city):
                self.submissions.append((query, city))
                task = "partial-fixture-%s" % len(self.submissions)
                self.tasks.append(task)
                return {"task_id": task, "state": "submitted", "cost_usd": "0.0006"}

            def pending_tasks_ready(self):
                self.polls += 1
                if self.polls > 1 and not self.resumed:
                    raise KeyboardInterrupt
                return {"task_ids": self.tasks if self.resumed else self.tasks[:2], "cost_usd": "0"}

            def get_search(self, task):
                self.reads.append(task)
                return {"state": "done", "cost_usd": "0", "items": [
                    {"url": "https://www.pagesjaunes.fr/pros/12345678", "title": "Agence WordPress"},
                    {"url": AGENCY_A, "title": "Agence WordPress"}]}

        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            batch = store.create_batch({**campaign_configuration(), "poll_seconds": 0})
            client = PartialClient()
            with self.assertRaises(KeyboardInterrupt):
                run_campaign(store, batch, client, collector=FakeCollector({}), progress=lambda _: None)
            self.assertEqual(store.batch(batch)["state"], "interrupted")
            self.assertEqual(len(client.submissions), 3)
            self.assertEqual(len(client.reads), 2)
            self.assertEqual(store.rows("SELECT * FROM tasks"), [])
            client.resumed = True
            result = run_campaign(store, batch, client, collector=FakeCollector(fixtures()), progress=lambda _: None)
            self.assertEqual(result["batch"]["state"], "complete")
            self.assertEqual((client.accounts, len(client.submissions), len(client.reads)), (1, 3, 3))
            self.assertEqual(store.api_totals()["committed_microusd"], 1800)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM api_calls WHERE operation='search_submit'")["n"], 3)
            self.assertEqual(len(store.rows("SELECT * FROM organizations")), 1)
            self.assertFalse(any("pagesjaunes" in task["url"] for task in store.rows("SELECT * FROM tasks")))
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM discoveries")["n"], 6)

    def test_explicit_larger_call_limit_keeps_one_shared_money_ledger(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            pilot = store.create_batch(configuration())
            for i in range(20):
                call, _ = store.reserve_api(pilot, "fixture", str(i), "0")
                store.finish_api(call["id"], result={"cost_usd": "0"})
            with self.assertRaises(BudgetExceeded):
                store.reserve_api(pilot, "fixture", "another", "0")
            campaign = store.create_batch(campaign_configuration())
            call, _ = store.reserve_api(campaign, "search_submit", "fixture", "0.1")
            self.assertEqual(store.api_totals()["calls"], 21)
            self.assertEqual(store.api_totals()["committed_microusd"], 100000)
            with self.assertRaises(BudgetExceeded):
                store.reserve_api(campaign, "search_submit", "more", "0.0006")
            for limit in (1001, True, 0):
                with self.assertRaises(ValueError):
                    store.create_batch({**configuration(), "max_api_calls": limit})

    def test_campaign_is_three_plain_queries_and_bounded_collection(self):
        config = campaign_configuration()
        self.assertEqual(len(config["queries"]), 3)
        self.assertEqual(config["max_api_calls"], 100)
        self.assertEqual(config["max_cost_usd"], "0.1")
        self.assertEqual(config["max_gets"], 500)
        self.assertEqual(campaign_configuration(max_api_calls=1000)['max_api_calls'], 1000)
        self.assertEqual(campaign_configuration(max_api_calls=1000)['max_cost_usd'], config['max_cost_usd'])
        with self.assertRaises(ValueError):
            campaign_configuration(max_api_calls=1001)
        for cities in ([], ["Lyon"] * 4, ['site:example.com'], ['"Lyon"']):
            with self.subTest(cities=cities), self.assertRaises(ValueError):
                campaign_configuration(cities)

    def test_real_pipeline_reused_without_wordpress_filtering_agency_cms(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            batch = store.create_batch({**campaign_configuration(["Grenoble"]), "poll_seconds": 0})
            client = BusinessClient(items=[{"url": AGENCY_A, "title": "Agence de création WordPress", "rank": 1}])
            result = run_campaign(store, batch, client, collector=FakeCollector(fixtures()), progress=lambda _: None)
            self.assertEqual(result["candidate_client_sites"], 1)
            self.assertEqual(result["qualification_run"]["analyses_created"], 2)
            calls = store.api_totals()
            run_campaign(store, batch, client, collector=FakeCollector({}), progress=lambda _: None)
            self.assertEqual(store.api_totals(), calls)


if __name__ == "__main__":
    unittest.main()
