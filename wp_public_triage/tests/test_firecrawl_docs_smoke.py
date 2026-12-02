"""The documentation pilot never explores arbitrary targets or reissues calls."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import firecrawl_docs_smoke as smoke
from wp_public_triage.cli import runner_lock
from wp_public_triage.firecrawl import FirecrawlClient, FirecrawlError
from wp_public_triage.provider_settings import OperatorLimitDeferred, set_limits
from wp_public_triage.storage import BudgetExceeded, Store


class FirecrawlDocsSmokeTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "fixture.sqlite3"
        with Store(self.path):
            pass
        self.balance = 10
        self.map_result = {
            "success": True, "creditsUsed": 1,
            "links": [{"url": "https://example.invalid/never-retained", "title": "non-retained title"}],
        }
        self.scrape_result = {
            "success": True,
            "data": {"links": ["https://example.invalid/never-retained"], "markdown": "NON_RETAINED_BODY",
                     "metadata": {"statusCode": 200, "other": "NON_RETAINED_METADATA"}},
        }
        self.api_key = self.enterContext(patch.object(smoke, "firecrawl_credentials", return_value="test-secret"))
        self.request = self.enterContext(patch.object(FirecrawlClient, "_request", side_effect=self.api))

    def api(self, method, endpoint, deadline, payload=None):
        self.assertGreater(deadline, 0)
        if method == "GET":
            self.assertEqual(endpoint, "/v2/team/credit-usage")
            self.assertIsNone(payload)
            return {"success": True, "data": {
                "planCredits": 1000, "remainingCredits": self.balance, "private": "NON_RETAINED_ACCOUNT"}}
        # A credit reservation must already be committed when transport starts.
        operation = smoke.MAP_OPERATION if endpoint == "/v2/map" else smoke.SCRAPE_OPERATION
        with Store(self.path, readonly=True) as reader:
            before = reader.one("SELECT state,result_json FROM api_calls WHERE operation=?", (operation,))
            self.assertEqual(before["state"], "running")
            self.assertEqual(json.loads(before["result_json"])["credits_reserved"], 1)
        self.assertEqual(method, "POST")
        if endpoint == "/v2/map":
            self.assertEqual(payload["url"], smoke.MAP_URL)
            self.assertEqual(payload["limit"], 10)
            self.assertEqual(payload["sitemap"], "only")
            self.assertFalse(payload["includeSubdomains"])
            return self.map_result
        self.assertEqual(endpoint, "/v2/scrape")
        self.assertEqual(payload["url"], smoke.SCRAPE_URL)
        self.assertEqual(payload["formats"], ["links", "markdown"])
        self.assertEqual(payload["maxAge"], 0)
        self.assertEqual(payload["proxy"], "basic")
        self.assertEqual(payload["parsers"], [])
        self.assertNotIn("actions", payload)
        return self.scrape_result

    def test_bounded_success_and_no_corpus_or_sensitive_contents(self):
        report = smoke.run_smoke(self.path)
        self.assertEqual(report["state"], "complete")
        self.assertEqual(report["api_calls"], 3)
        # The missing per-call credit receipt on Scrape is not treated as free.
        self.assertEqual((report["credits_confirmed"], report["credits_pending"]), (1, 1))
        self.assertEqual(report["calls"][-1]["statusCode"], 200)
        self.assertEqual(report["calls"][1]["link_count"], 1)
        with Store(self.path, readonly=True) as reader:
            self.assertEqual(reader.api_totals(), {"calls": 3, "committed_microusd": 0})
            self.assertFalse(reader.one("SELECT id FROM discoveries"))
            self.assertFalse(reader.one("SELECT id FROM sites"))
            self.assertFalse(reader.one("SELECT id FROM tasks"))
            evidence = json.dumps(reader.rows("SELECT * FROM api_calls"))
        combined = evidence + json.dumps(report)
        for sensitive in ("never-retained", "non-retained title", "NON_RETAINED_BODY",
                          "NON_RETAINED_METADATA", "NON_RETAINED_ACCOUNT", "test-secret"):
            self.assertNotIn(sensitive, combined)
        self.api_key.side_effect = AssertionError("No credential re-read")
        replay = smoke.run_smoke(self.path)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["batch_id"], report["batch_id"])
        self.assertEqual(self.request.call_count, 3)

    def test_low_balance_only_free_preflight(self):
        self.balance = 1
        result = smoke.run_smoke(self.path)
        self.assertEqual(result["state"], "limited")
        self.assertEqual(result["api_calls"], 1)
        self.assertEqual(result["credits_pending"], 0)
        self.assertEqual(self.request.call_count, 1)

    def test_malformed_map_preserves_reservation_and_does_not_scrape(self):
        self.map_result["links"] *= 11
        result = smoke.run_smoke(self.path)
        self.assertEqual(result["state"], "error")
        self.assertEqual(result["calls"][-1]["state"], "indeterminate")
        self.assertEqual(result["credits_pending"], 1)
        self.assertEqual(self.request.call_count, 2)
        self.assertTrue(smoke.run_smoke(self.path)["replayed"])
        self.assertEqual(self.request.call_count, 2)

    def test_pause_and_budget_before_network(self):
        with Store(self.path) as store:
            set_limits(store, {"paused": True})
        with self.assertRaises(ValueError):
            smoke.run_smoke(self.path)
        with Store(self.path) as store:
            set_limits(store, {"paused": False, "max_api_calls_per_campaign": 2})
        with self.assertRaises(BudgetExceeded):
            smoke.run_smoke(self.path)
        with Store(self.path) as store:
            set_limits(store, {"max_api_calls_per_campaign": 3, "daily_api_calls": 2})
        with self.assertRaises((BudgetExceeded, OperatorLimitDeferred)):
            smoke.run_smoke(self.path)
        self.assertEqual(self.request.call_count, 0)

    def test_existing_runner_prevents_network(self):
        with runner_lock(self.path):
            with self.assertRaises(ValueError):
                smoke.run_smoke(self.path)
        self.assertEqual(self.request.call_count, 0)
