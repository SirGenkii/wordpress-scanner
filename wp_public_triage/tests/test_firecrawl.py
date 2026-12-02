"""Contract, accounting and provider routing for Firecrawl Search."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from wp_public_triage.firecrawl import (
    ACCOUNT_OPERATION, FirecrawlClient, FirecrawlError, SEARCH_OPERATION, campaign_credits,
)
from wp_public_triage.management import create_campaign, enqueue_existing_campaign, get_job, job_action, list_campaigns
from wp_public_triage.management_worker import run_once
from wp_public_triage.provider_lane import prepare_provider_job, tick_provider_lane
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import Store
from wp_public_triage.tests.test_provider_lane import Client as DataForSEOFixture


class FirecrawlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / "corpus.sqlite3")
        self.addCleanup(self.store.close)
        self.key = self.enterContext(patch("wp_public_triage.provider_settings.firecrawl_credentials", return_value="secret-fixture"))
        self.requests = self.enterContext(patch.object(FirecrawlClient, "_request", side_effect=self.api))
        self.balance = 1000
        self.plan = 1000
        self.credits = 4
        self.search_error = None
        self.after_balance = lambda: None

    def api(self, method, path, deadline, payload=None):
        self.assertGreater(deadline, time.monotonic())
        if method == "GET":
            self.assertEqual(path, "/v2/team/credit-usage")
            self.after_balance()
            return {"success": True, "data": {"planCredits": self.plan, "remainingCredits": self.balance}}
        self.assertEqual(path, "/v2/search")
        self.assertEqual(payload["country"], "FR")
        self.assertEqual(payload["sources"], ["web"])
        self.assertNotIn("scrapeOptions", payload)
        if self.search_error:
            raise self.search_error
        return {"success": True, "creditsUsed": self.credits, "data": {"web": [
            {"url": "https://www.example.org/?source=result", "title": "Atelier de la ville"},
            {"url": "https://person:sensitive@example.net/", "title": "Invalid"},
            {"url": "https://example.net/?key=secret-fixture", "title": "Invalid secret"},
        ]}}

    def campaign(self, *, firecrawl=True, **changes):
        return create_campaign(self.store, {"name": "Villes fixture", "channel": "business", "cities": ["Pau"],
                                           "activity": "traiteur", **({"provider": "firecrawl", "result_limit": 20}
                                                                       if firecrawl else {}), **changes})

    def no_dataforseo(self, _path):
        self.fail("Firecrawl doit fonctionner indépendamment de DataForSEO")

    def prepare(self, job):
        return prepare_provider_job(self.store, job["id"], client_factory=self.no_dataforseo)

    def test_receipt_materializes_exact_provenance_and_replays_without_key_or_network(self):
        job = self.campaign()
        prepared = self.prepare(job)
        self.assertEqual(prepared["phase"], "ready")
        self.assertEqual((prepared["credits_reserved"], prepared["credits_used"]), (4, 4))
        search = self.store.one("SELECT * FROM api_calls WHERE operation=?", (SEARCH_OPERATION,))
        evidence = self.store.one("SELECT * FROM discoveries")
        self.assertEqual((search["query"], evidence["source"], evidence["api_call_id"], evidence["observed_at"]),
                         ("traiteur Pau site officiel", "firecrawl", search["id"], search["created_at"]))
        self.assertEqual(evidence["url"], "https://www.example.org/?source=result")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM discoveries")["n"], 1)
        self.assertEqual(self.store.api_totals(), {"calls": 2, "committed_microusd": 0})
        self.assertEqual(self.store.one("SELECT result_json FROM api_calls WHERE operation=?", (ACCOUNT_OPERATION,))["result_json"],
                         '{"cost_usd": "0"}')
        self.assertEqual(list_campaigns(self.store)["campaigns"][0]["firecrawl_credits"], {"confirmed": 4, "reserved": 0})
        self.key.side_effect = AssertionError("Relecture sans clé")
        self.assertEqual(self.prepare(job)["phase"], "not_required")
        self.assertEqual(self.requests.call_count, 2)

    def test_denied_credit_has_no_post_and_unknown_outcome_is_not_resent(self):
        free = self.campaign()
        self.balance = 1
        self.assertEqual(self.prepare(free)["reason_code"], "firecrawl_quota")
        self.assertEqual(self.requests.call_count, 1)
        self.balance = 1000
        uncertain = self.campaign(cities=["Gap"])
        self.search_error = FirecrawlError("Échéance", kind="timeout", indeterminate=True)
        status = self.prepare(uncertain)
        self.assertEqual(status["reason_code"], "firecrawl_timeout")
        self.assertTrue(status["indeterminate"])
        self.assertEqual(self.prepare(uncertain)["reason_code"], "firecrawl_receipt")
        self.assertEqual(self.requests.call_count, 3)
        self.assertEqual(campaign_credits(self.store, [status["batch_id"]]), {"confirmed": 0, "reserved": 4})

    def test_no_paid_plan_and_no_call_if_campaign_allows_only_one(self):
        too_small = self.campaign(limits={"max_api_calls": 1})
        self.assertEqual(self.prepare(too_small)["phase"], "limited")
        self.assertEqual(self.requests.call_count, 0)
        paid = self.campaign(cities=["Gap"])
        self.plan = 5000
        self.assertEqual(self.prepare(paid)["reason_code"], "firecrawl_quota")
        self.assertEqual(self.requests.call_count, 1)

    def test_cancel_during_balance_prevents_search(self):
        job = self.campaign()
        self.after_balance = lambda: job_action(self.store, job["id"], "cancel")
        self.assertEqual(self.prepare(job)["phase"], "paused")
        self.assertEqual(get_job(self.store, job["id"])["state"], "cancelled")
        self.assertEqual(self.requests.call_count, 1)

    def test_daily_cap_checks_both_calls_before_using_the_credit_endpoint(self):
        set_limits(self.store, {"daily_api_calls": 2})
        first = self.campaign()
        self.assertEqual(self.prepare(first)["phase"], "ready")
        second = self.campaign(cities=["Gap"])
        with patch("wp_public_triage.firecrawl.SEARCH_INTERVAL", -10):
            self.assertEqual(self.prepare(second)["phase"], "deferred")
        self.assertEqual(self.requests.call_count, 2)

    def test_resume_manifest_keeps_the_same_owner_and_receipt(self):
        job = self.campaign()
        self.assertEqual(self.prepare(job)["phase"], "ready")
        campaign_id = get_job(self.store, job["id"])["campaign_id"]
        job_action(self.store, job["id"], "pause")
        resumed = enqueue_existing_campaign(self.store, campaign_id)
        self.assertEqual((resumed["id"], resumed["state"]), (job["id"], "queued"))
        self.assertEqual(self.prepare(job)["phase"], "not_required")
        self.assertEqual(self.requests.call_count, 2)

    def test_distinct_campaigns_advance_while_standard_is_waiting(self):
        standard = self.campaign(firecrawl=False)
        firecrawl = self.campaign()
        dfs = DataForSEOFixture()
        factory = lambda _: dfs
        self.assertNotEqual(standard["id"], firecrawl["id"])
        self.assertEqual(prepare_provider_job(self.store, standard["id"], client_factory=factory)["phase"], "waiting")
        turn = tick_provider_lane(self.store, active_job_id=standard["id"], client_factory=factory)
        self.assertEqual((turn["job_id"], turn["phase"], dfs.posts, dfs.polls), (firecrawl["id"], "ready", 1, 0))

    def test_rate_guard_defers_other_city_without_an_account_call(self):
        first = self.campaign(cities=["Pau"])
        second = self.campaign(cities=["Gap"])
        self.assertEqual(self.prepare(first)["phase"], "ready")
        waiting = self.prepare(second)
        self.assertEqual(waiting["reason_code"], "firecrawl_cadence")
        self.assertEqual(self.requests.call_count, 2)
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        with self.store.transaction():
            self.store.db.execute("UPDATE api_calls SET created_at=? WHERE operation=?", (past, SEARCH_OPERATION))
        self.assertEqual(self.prepare(second)["phase"], "ready")

    def test_prefetches_another_agency_city_during_portfolio_work(self):
        job = self.campaign(channel="agency", activity=None, cities=["Pau", "Gap"])
        with patch("wp_public_triage.firecrawl.SEARCH_INTERVAL", -10):
            first = self.prepare(job)
            second = self.prepare(job)
        self.assertEqual((first["phase"], second["phase"]), ("ready", "ready"))
        self.assertNotEqual(first["batch_id"], second["batch_id"])
        recorded = self.store.rows("SELECT query FROM api_calls WHERE operation=? ORDER BY id", (SEARCH_OPERATION,))
        self.assertEqual([row["query"] for row in recorded], ["agence WordPress réalisations Pau", "agence WordPress réalisations Gap"])

    def test_ordinary_worker_collects_both_campaign_channels(self):
        for channel in ("agency", "business"):
            with self.subTest(channel=channel):
                city = "Pau" if channel == "agency" else "Gap"
                request = {"provider": "firecrawl", "channel": channel, "cities": [city],
                           "result_limit": 20, "limits": {"max_gets": 1}}
                if channel == "business":
                    request["activity"] = "traiteur"
                job = create_campaign(self.store, {"name": city, **request})
                with patch("wp_public_triage.firecrawl.SEARCH_INTERVAL", -10), patch(
                        "wp_public_triage.collection.public_endpoint", side_effect=ValueError("test public guard")):
                    for _ in range(10):
                        run_once(self.store.path, client_factory=self.no_dataforseo)
                        current = get_job(self.store, job["id"])
                        if current["state"] in {"complete", "limited", "error", "stopped"}:
                            break
                self.assertIn(current["state"], {"complete", "limited"})
                self.assertEqual(current["provider_lane"]["phase"], "ready")
                tasks = self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=?", (current["provider_lane"]["batch_id"],))["n"]
                self.assertGreater(tasks, 0)
