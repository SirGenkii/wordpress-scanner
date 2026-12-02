"""Database discovery reserves once and keeps provider claims separate."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from wp_public_triage.database_discovery import (
    database_discovery_catalog, database_discovery_configuration,
    database_query_key, discover_database, validate_database_discovery_configuration,
)
from wp_public_triage.dataforseo import ProviderError, database_search_cost
from wp_public_triage.provider_settings import OperatorLimitDeferred, set_limits
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import BudgetExceeded, Store, dumps


def account():
    return {"cost_usd": "0", "balance_usd": "1", "rate_limits": {},
            "cost_limits": {"day": {"total": "0.2"}}}


class DatabaseClient:
    def __init__(self, *, error=None, items=None, balance="1", result=None):
        self.account_calls = 0
        self.posts = []
        self.error, self.balance = error, balance
        self.items = items if items is not None else [{
            "url": "https://independent.example/", "title": "Maison Acme",
            "type": "organic", "resolution_state": "direct_url", "rank": 1,
            "provider_evidence": {"classification_only": True, "records": [
                {"title": "Acme Paris", "requested_technology": "wordpress"},
                {"title": "Acme Lyon", "requested_technology": "wordpress"}]}}]
        self.result = result

    def account(self):
        self.account_calls += 1
        return {**account(), "balance_usd": self.balance}

    def _post(self, source, selector, options):
        self.posts.append((source, selector, options))
        if self.error:
            raise self.error
        if self.result is not None:
            return self.result
        # Two provider records can share one site; charging follows records,
        # never the count remaining after site deduplication.
        cost = database_search_cost(source, 3)
        return {"state": "done", "cost_usd": str(cost), "request_id": "fixture-provider-id",
                "items": deepcopy(self.items), "payload": {
                    "items": deepcopy(self.items), "returned_count": 3,
                    "excluded_items": [{"reason": "missing_site", "title": "Sans site"}]}}

    def business_listings(self, category, **options):
        return self._post("business_listings", category, options)

    def domains_by_technology(self, technology, **options):
        return self._post("technology", technology, options)


class DatabaseConfigurationTests(unittest.TestCase):
    def test_exact_finite_national_scopes_and_cost_preview_without_account(self):
        catalogue = database_discovery_catalog()
        self.assertEqual({source["id"] for source in catalogue["sources"]}, {"business_listings", "technology"})
        self.assertEqual(catalogue["max_results"], 100)
        self.assertEqual(catalogue["default_limit"], 50)
        self.assertEqual({row["id"] for row in catalogue["technologies"]}, {"wordpress", "woocommerce"})
        self.assertIn("catering_service", {row["id"] for row in catalogue["categories"]})
        for source, options, price in [
            ("business_listings", {"category": "campground"}, "0.03000"),
            ("technology", {"technology": "wordpress"}, "0.0720"),
        ]:
            with self.subTest(source=source):
                config = database_discovery_configuration(source, **options, max_api_calls=17)
                self.assertEqual(config["queries"], [])
                self.assertFalse(config["append_city"])
                self.assertEqual(config["max_businesses"], 50)
                self.assertEqual(config["max_gets"], 300)
                self.assertEqual(config["max_api_calls"], 17)
                self.assertEqual(config["city"], "France")
                self.assertEqual(config["geography_policy"], "provider_scope_not_observed_location")
                self.assertEqual(validate_database_discovery_configuration(config), config)
                preview = database_discovery_catalog(source=source, **options)["preview"]
                self.assertEqual(Decimal(preview["nominal_cost_usd"]), Decimal(price))
                self.assertEqual(preview["scope_label"], "France")
                self.assertEqual(preview["query_count"], 1)
                self.assertNotIn("wordpress", config)
                self.assertNotIn("cms", config)

    def test_invalid_or_mixed_scope_is_rejected_without_a_provider(self):
        cases = [
            (None, {}), ([], {}), ("other", {}), ("technology", {}),
            ("technology", {"technology": "drupal"}),
            ("technology", {"technology": "wordpress", "category": "campground"}),
            ("business_listings", {}),
            ("business_listings", {"category": "campground", "technology": "wordpress"}),
            ("business_listings", {"category": "site:.fr"}),
            ("business_listings", {"category": "campground\n"}),
            ("technology", {"technology": "wordpress", "limit": True}),
            ("technology", {"technology": "wordpress", "limit": 0}),
            ("technology", {"technology": "wordpress", "limit": 101}),
        ]
        for source, options in cases:
            with self.subTest(source=source, options=options), self.assertRaises((ValueError, ProviderError)):
                database_discovery_configuration(source, **options)

    def test_paid_scope_cannot_be_mutated_but_time_and_get_caps_can_be_lowered(self):
        config = database_discovery_configuration("technology", technology="wordpress")
        for change in [{"queries": ["other"]}, {"country": "Belgium"}, {"language": "en"},
                       {"database_source": "business_listings"}, {"database_limit": 100},
                       {"database_category": "campground"}, {"max_businesses": 100},
                       {"search_preset": "undefined_key_fr"}, {"search_profile": "sector"},
                       {"direct_discovery_kind": "public-business-links-1"},
                       {"database_discovery_kind": "unknown"}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_database_discovery_configuration({**config, **change})
        self.assertEqual(validate_database_discovery_configuration(
            {**config, "max_gets": 1, "max_seconds": 1, "task_seconds": 1})["max_gets"], 1)
        self.assertEqual(database_query_key(config), database_query_key(deepcopy(config)))
        self.assertNotEqual(database_query_key(config), database_query_key(
            database_discovery_configuration("technology", technology="wordpress", limit=51)))


class DatabasePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No live network"))
        network.start(); self.addCleanup(network.stop)

    def batch(self, source="technology", *, limits=None, **options):
        scope = {"technology": "wordpress"} if source == "technology" else {"category": "campground"}
        config = database_discovery_configuration(source, **{**scope, **options})
        return self.store.create_batch({**config, **(limits or {})}, source="business")

    def run_discovery(self, batch, client):
        return discover_database(self.store, batch, client, time.monotonic() + 5, progress=lambda _: None)

    def test_each_source_reserves_first_then_records_provenance_without_cms_observations(self):
        for source in ["business_listings", "technology"]:
            with self.subTest(source=source):
                batch = self.batch(source)
                client = DatabaseClient()
                original = client._post
                def reserved_post(source, selector, options):
                    call = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=?", (batch, source))
                    self.assertIsNotNone(call)
                    self.assertEqual(call["state"], "running")
                    self.assertEqual(call["reserved_microusd"], int(database_search_cost(source, 50)*1000000))
                    return original(source, selector, options)
                client._post = reserved_post
                result = self.run_discovery(batch, client)
                self.assertEqual(client.account_calls, 1)
                self.assertEqual(client.posts[0][2], {"limit": 50, "country": "FR"})
                self.assertGreater(client.timeout, 0)
                self.assertLessEqual(client.timeout, 5)
                call = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=?", (batch, source))
                discovered = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
                self.assertEqual(discovered["api_call_id"], call["id"])
                self.assertEqual(discovered["observed_at"], call["created_at"])
                item = json.loads(discovered["data_json"])
                self.assertEqual(len(item["provider_evidence"]["records"]), 2)
                self.assertTrue(item["provider_evidence"]["classification_only"])
                self.assertEqual(json.loads(call["result_json"])["payload"]["excluded_items"],
                                 result["payload"]["excluded_items"])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM sites")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 0)

    def test_completed_live_result_replays_without_account_and_keeps_original_date(self):
        batch = self.batch()
        client = DatabaseClient()
        self.run_discovery(batch, client)
        original = self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
        calls = self.store.rows("SELECT * FROM api_calls ORDER BY id")
        self.run_discovery(batch, None)
        self.assertEqual((client.account_calls, len(client.posts)), (1, 1))
        self.assertEqual(self.store.rows("SELECT * FROM api_calls ORDER BY id"), calls)
        self.assertEqual(self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (batch,)), original)
        with self.store.transaction():
            self.store.db.execute("DELETE FROM discoveries WHERE batch_id=?", (batch,))
        self.run_discovery(batch, None)
        recovered = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
        self.assertEqual(recovered["observed_at"], original[0]["observed_at"])
        self.assertEqual(recovered["api_call_id"], original[0]["api_call_id"])
        self.assertEqual(self.store.rows("SELECT * FROM api_calls ORDER BY id"), calls)

    def test_interruption_after_saved_response_reuses_it_instead_of_paying_again(self):
        batch = self.batch()
        client = DatabaseClient()
        with patch.object(self.store, "add_discovery", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_discovery(batch, client)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM discoveries")["n"], 0)
        self.assertEqual(self.store.one("SELECT state FROM api_calls WHERE operation='technology'")["state"], "done")
        self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, len(client.posts)), (1, 1))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM discoveries")["n"], 1)

    def test_known_refusal_and_unknown_charge_are_never_reposted(self):
        for indeterminate, cost in [(False, "0"), (True, None)]:
            batch = self.batch()
            client = DatabaseClient(error=ProviderError("Refus fixture", indeterminate=indeterminate, reported_cost=cost))
            for attempt in range(2):
                with self.assertRaises(ProviderError):
                    self.run_discovery(batch, client)
            self.assertEqual((client.account_calls, len(client.posts)), (1, 1))
            call = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='technology'", (batch,))
            self.assertEqual(call["state"], "indeterminate" if indeterminate else "failed")
            self.assertEqual(call["actual_microusd"], None if cost is None else 0)
            self.assertEqual(call["reserved_microusd"], 72000)

    def test_malformed_result_keeps_unknown_reservation_and_unexpected_actual_cost_is_recorded(self):
        for result, state, actual in [
            ({"state": "done", "items": []}, "indeterminate", None),
            ({"state": "done", "items": [], "cost_usd": "0.09"}, "failed", 90000),
        ]:
            batch = self.batch("business_listings")
            client = DatabaseClient(result=result)
            with self.assertRaises(ProviderError):
                self.run_discovery(batch, client)
            row = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='business_listings'", (batch,))
            self.assertEqual((row["state"], row["actual_microusd"]), (state, actual))

    def test_invalid_configuration_rejected_before_account_or_ledger(self):
        batch = self.batch()
        config = self.store.batch(batch)["config"]
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps({**config, "database_limit": 100}), batch))
        client = DatabaseClient()
        with self.assertRaises(ValueError):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_whole_request_cost_and_two_call_allowance_checked_before_account(self):
        batch = self.batch(limits={"max_api_calls": 1})
        client = DatabaseClient()
        with self.assertRaises(BudgetExceeded):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        self.assertEqual(self.store.api_totals()["calls"], 0)
        batch = self.batch(limits={"managed_campaign_id": "abcdef123456", "managed_api_call_allowance": 1})
        with self.assertRaises(BudgetExceeded):
            self.run_discovery(batch, client)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        batch = self.batch()
        paid, _ = self.store.reserve_api(batch, "historical", "retained", "0.09")
        self.store.finish_api(paid["id"], {"cost_usd": "0.09"})
        with self.assertRaises(BudgetExceeded):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        self.assertEqual(self.store.api_totals()["calls"], 1)

    def test_daily_money_and_call_limits_apply_before_the_account_request(self):
        client = DatabaseClient()
        batch = self.batch()
        for changes in [{"daily_api_calls": 1}, {"daily_api_calls": None, "daily_api_usd": "0.01"}]:
            set_limits(self.store, changes)
            with self.assertRaises(OperatorLimitDeferred):
                self.run_discovery(batch, client)
            self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual((client.account_calls, client.posts), (0, []))

    def test_insufficient_provider_credit_does_not_make_a_paid_request(self):
        batch = self.batch()
        client = DatabaseClient(balance="0.01")
        with self.assertRaises(ProviderError):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (1, []))
        self.assertEqual(self.store.api_totals()["calls"], 1)

    def standard_submission(self, *, partial=False):
        config = configuration(search_mode="standard")
        if partial:
            config["queries"] = ["agence WordPress Lyon", "agence WordPress Paris"]
        old = self.store.create_batch(config)
        paid, _ = self.store.reserve_api(old, "search_submit", config["queries"][0], "0.0006")
        self.store.finish_api(paid["id"], {"cost_usd": "0.0006",
                                          "task_id": "11300000-0000-0000-0000-000000000001"})
        return old

    def test_partial_paid_standard_group_blocks_new_live_before_account(self):
        self.standard_submission(partial=True)
        batch, client = self.batch(), DatabaseClient()
        before = self.store.rows("SELECT * FROM api_calls ORDER BY id")
        with self.assertRaisesRegex(BudgetExceeded, "Standard partiellement"):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        self.assertEqual(self.store.rows("SELECT * FROM api_calls ORDER BY id"), before)

    def test_paid_standard_results_keep_their_read_and_readiness_call_slots(self):
        self.standard_submission()
        batch, client = self.batch(limits={"max_api_calls": 4}), DatabaseClient()
        with self.assertRaises(BudgetExceeded):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        config = self.store.batch(batch)["config"]
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?",
                                  (dumps({**config, "max_api_calls": 5}), batch))
        self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, len(client.posts)), (1, 1))
        self.assertEqual(self.store.api_totals()["calls"], 3)

    def test_daily_call_ceiling_also_preserves_paid_standard_result_slots(self):
        self.standard_submission()
        batch, client = self.batch(), DatabaseClient()
        set_limits(self.store, {"daily_api_calls": 4})
        with self.assertRaises(OperatorLimitDeferred):
            self.run_discovery(batch, client)
        self.assertEqual((client.account_calls, client.posts), (0, []))
        self.assertEqual(self.store.api_totals()["calls"], 1)

    def test_explicit_provider_budget_reuses_the_same_ledger_without_reset(self):
        old = self.batch()
        paid, _ = self.store.reserve_api(old, "historical", "retained", "0.0998")
        self.store.finish_api(paid["id"], {"cost_usd": "0.0998"})
        proof, _ = self.store.reserve_api(old, "account", "account", "0")
        self.store.finish_api(proof["id"], account())
        self.store.authorize_provider_budget(proof["id"], "Owner delegates to configured daily provider limit")
        before = self.store.rows("SELECT * FROM api_calls ORDER BY id")
        batch = self.batch()
        client = DatabaseClient()
        self.run_discovery(batch, client)
        self.assertGreater(self.store.api_totals()["committed_microusd"], 100000)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls WHERE id<=? ORDER BY id", (proof["id"],)), before)
        self.assertEqual((client.account_calls, len(client.posts)), (1, 1))


if __name__ == "__main__":
    unittest.main()
