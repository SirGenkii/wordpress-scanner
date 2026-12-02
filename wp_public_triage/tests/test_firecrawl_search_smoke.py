"""A finite documentation-only search profile comparison, without site visits."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import firecrawl_search_smoke as smoke
from wp_public_triage.cli import runner_lock
from wp_public_triage.firecrawl import FirecrawlClient, FirecrawlError, SEARCH_OPERATION
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import BudgetExceeded, Store


class FirecrawlSearchSmokeTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "fixture.sqlite3"
        with Store(self.path):
            pass
        self.balance = 5
        self.filtered_error = None
        self.fixture_secret = "NEVER_RETAINED"
        self.key = self.enterContext(patch.object(smoke, "firecrawl_credentials", return_value="test-secret"))
        self.request = self.enterContext(patch.object(FirecrawlClient, "_request", side_effect=self.api))
        self.wait = self.enterContext(patch.object(smoke.time, "sleep"))

    def api(self, method, endpoint, deadline, payload=None):
        self.assertGreater(deadline, 0)
        if method == "GET":
            self.assertEqual(endpoint, "/v2/team/credit-usage")
            return {"success": True, "data": {"planCredits": 1000, "remainingCredits": self.balance,
                                              "private": self.fixture_secret}}
        self.assertEqual((method, endpoint), ("POST", "/v2/search"))
        self.assertEqual(payload["query"], smoke.QUERY)
        self.assertEqual(payload["limit"], 5)
        self.assertEqual(payload["sources"], ["web"])
        self.assertTrue(payload["safe"])
        self.assertFalse(payload["domainTools"])
        self.assertNotIn("scrapeOptions", payload)
        self.assertNotIn("actions", payload)
        with Store(self.path, readonly=True) as reader:
            receipt = reader.one("SELECT * FROM api_calls WHERE operation=? AND state='running'", (SEARCH_OPERATION,))
        self.assertEqual(json.loads(receipt["result_json"])["credits_reserved"], 2)
        self.assertEqual(json.loads(receipt["query"]), payload)
        if not payload["highlights"]:
            self.assertNotIn("includeDomains", payload)
            return {"success": True, "creditsUsed": 2, "data": {"web": [
                {"url": "https://docs.firecrawl.dev/page#fragment", "description": self.fixture_secret},
                {"url": "https://docs.firecrawl.dev/page", "description": self.fixture_secret},
                {"url": "https://example.invalid/NEVER_RETAINED", "description": self.fixture_secret},
                {"url": "http://ident:pass@example.invalid/"},
            ]}}
        self.assertEqual(payload["includeDomains"], ["docs.firecrawl.dev"])
        if self.filtered_error:
            raise self.filtered_error
        return {"success": True, "data": {"web": [
            {"url": "https://docs.firecrawl.dev/second", "description": self.fixture_secret},
            {"url": "https://docs.firecrawl.dev/third", "description": self.fixture_secret},
        ]}}

    def test_two_profiles_return_only_aggregate_and_keep_reservations(self):
        report = smoke.run_smoke(self.path)
        self.assertEqual(report["state"], "complete")
        self.assertEqual((report["api_calls"], report["credits_confirmed"], report["credits_pending"]), (3, 2, 2))
        a, b = report["calls"][1:]
        self.assertEqual((a["profile"], a["result_count"], a["valid_url_count"], a["doc_results"],
                          a["unique_urls"], a["unique_doc_urls"]), ("standard_description", 4, 3, 2, 2, 1))
        self.assertEqual((b["profile"], b["doc_results"], b["unique_doc_urls"]), ("filtered_highlights", 2, 2))
        self.wait.assert_called_once()
        with Store(self.path, readonly=True) as store:
            self.assertFalse(store.one("SELECT id FROM discoveries"))
            self.assertFalse(store.one("SELECT id FROM sites"))
            ledger = json.dumps(store.rows("SELECT * FROM api_calls"))
            self.assertEqual(store.api_totals(), {"calls": 3, "committed_microusd": 0})
        for forbidden in (self.fixture_secret, "https://docs.firecrawl.dev/page", "example.invalid", "test-secret"):
            self.assertNotIn(forbidden, ledger + json.dumps(report))
        self.key.side_effect = AssertionError("No credential re-read")
        self.assertTrue(smoke.run_smoke(self.path)["replayed"])
        self.assertEqual(self.request.call_count, 3)

    def test_insufficient_credits_only_balance(self):
        self.balance = 3
        report = smoke.run_smoke(self.path)
        self.assertEqual((report["state"], report["api_calls"], report["credits_pending"]), ("limited", 1, 0))
        self.assertEqual(self.request.call_count, 1)

    def test_unknown_second_call_not_repeated(self):
        self.filtered_error = FirecrawlError("NEVER_RETAINED", kind="timeout", indeterminate=True)
        report = smoke.run_smoke(self.path)
        self.assertEqual(report["state"], "error")
        self.assertEqual(report["calls"][-1]["state"], "indeterminate")
        self.assertEqual((report["credits_confirmed"], report["credits_pending"]), (2, 2))
        self.assertNotIn(self.fixture_secret, json.dumps(report))
        self.assertTrue(smoke.run_smoke(self.path)["replayed"])
        self.assertEqual(self.request.call_count, 3)

    def test_operator_call_budget_and_lock(self):
        with runner_lock(self.path):
            with self.assertRaises(ValueError):
                smoke.run_smoke(self.path)
        with Store(self.path) as store:
            set_limits(store, {"max_api_calls_per_campaign": 2})
        with self.assertRaises(BudgetExceeded):
            smoke.run_smoke(self.path)
        self.assertEqual(self.request.call_count, 0)
