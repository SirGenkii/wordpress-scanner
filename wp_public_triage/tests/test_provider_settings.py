"""Secret confidentiality, persistent caps and operator controls."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.pipeline import configuration
from wp_public_triage.provider_settings import (
    OperatorLimitDeferred, VaultError, firecrawl_credentials, get_limits, limit_status, provider_credentials, provider_status, save_provider, set_limits,
)
from wp_public_triage.storage import BudgetExceeded, Store


class ProviderSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.env = patch.dict(os.environ, {"WP_VAULT_KEY": Fernet.generate_key().decode(),
            "WP_LEGACY_CREDENTIALS_FILE": str(Path(self.tmp.name) / "missing.env"),
            "DATAFORSEO_LOGIN": "", "DATAFORSEO_PASSWORD": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.batch = self.store.create_batch(configuration(), source="import")

    def save(self):
        return save_provider(self.path, {"provider": "dataforseo", "login": "fixture-login", "password": "fixture-secret"})

    def test_credentials_are_encrypted_and_never_returned_by_status_or_written_to_database(self):
        before = self.store.db.total_changes
        result = self.save()
        raw = (self.path.parent / "private/providers.enc").read_bytes()
        self.assertNotIn(b"fixture-secret", raw)
        self.assertNotIn(b"fixture-login", raw)
        self.assertNotIn("fixture-secret", json.dumps(result))
        self.assertNotIn("fixture-login", json.dumps(result))
        credentials = provider_credentials(self.path)
        self.assertEqual((credentials.login, credentials.password), ("fixture-login", "fixture-secret"))
        self.assertNotIn("fixture-secret", repr(credentials))
        self.assertEqual(self.store.db.total_changes, before)
        self.assertEqual(stat.S_IMODE((self.path.parent / "private").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.path.parent / "private/providers.enc").stat().st_mode), 0o600)

    def test_disable_prevents_legacy_environment_fallback(self):
        self.save()
        with patch.dict(os.environ, {"DATAFORSEO_LOGIN": "environment-login", "DATAFORSEO_PASSWORD": "environment-secret"}):
            state = save_provider(self.path, {"provider": "dataforseo", "action": "disable"})
            self.assertFalse(state["configured"][0]["configured"])
            with self.assertRaises(ProviderError):
                provider_credentials(self.path)
        self.assertNotIn(b"fixture-secret", (self.path.parent / "private/providers.enc").read_bytes())

    def test_wrong_or_missing_master_key_never_silently_reactivates_environment_credentials(self):
        self.save()
        for key in ("", Fernet.generate_key().decode(), "invalid"):
            with self.subTest(key_present=bool(key)), patch.dict(os.environ, {"WP_VAULT_KEY": key,
                    "DATAFORSEO_LOGIN": "environment-login", "DATAFORSEO_PASSWORD": "environment-secret"}):
                self.assertFalse(provider_status(self.path)["vault_ready"])
                with self.assertRaises(ProviderError):
                    provider_credentials(self.path)

    def test_firecrawl_vault_rotation_replaces_the_secret_without_exposing_it(self):
        save_provider(self.path, {"provider": "firecrawl", "api_key": "first-key"})
        state = save_provider(self.path, {"provider": "firecrawl", "api_key": "second-key"})
        entry = next(x for x in state["configured"] if x["id"] == "firecrawl")
        self.assertTrue(entry["configured"])
        self.assertTrue(entry["credentials_available"])
        self.assertEqual(firecrawl_credentials(self.path), "second-key")
        self.assertNotIn("second-key", json.dumps(state))
        save_provider(self.path, {"provider": "firecrawl", "action": "disable"})
        with self.assertRaises(ProviderError):
            firecrawl_credentials(self.path)

    def test_unrecognized_provider_fields_and_secret_controls_are_rejected_safely(self):
        for data in ({"provider": "https://evil.example/", "api_key": "secret"},
                     {"provider": "firecrawl", "api_key": "secret", "endpoint": "http://127.0.0.1"},
                     {"provider": "dataforseo", "login": "login", "password": "bad\nsecret"}):
            with self.subTest(data=data), self.assertRaises(VaultError) as error:
                save_provider(self.path, data)
            self.assertNotIn("bad\nsecret", str(error.exception))

    def test_symlink_or_corrupted_vault_cannot_be_followed_or_replaced(self):
        private = self.path.parent / "private"
        private.mkdir()
        victim = self.path.parent / "victim"
        victim.write_text("unchanged")
        (private / "providers.enc").symlink_to(victim)
        with self.assertRaises(VaultError):
            self.save()
        self.assertEqual(victim.read_text(), "unchanged")
        (private / "providers.enc").unlink()
        (private / "providers.enc").write_bytes(b"corrupted")
        with self.assertRaises(VaultError):
            self.save()

    def test_limits_are_additional_and_saving_never_resets_prior_reservations(self):
        call, _ = self.store.reserve_api(self.batch, "fixture", "old", ".0006")
        before = self.store.rows("SELECT * FROM api_calls")
        set_limits(self.store, {"daily_api_usd": ".0006", "daily_api_calls": 1})
        self.assertEqual(self.store.rows("SELECT * FROM api_calls"), before)
        with self.assertRaises(OperatorLimitDeferred) as deferred:
            self.store.reserve_api(self.batch, "fixture", "new", ".0006")
        self.assertGreater(deferred.exception.retry_after_seconds, 0)
        self.assertEqual(self.store.reserve_api(self.batch, "fixture", "old", ".0006")[0]["id"], call["id"])
        self.assertEqual(limit_status(self.store)["daily_usage"]["committed_microusd"], 600)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["n"], 1)

    def test_local_cost_cap_allows_free_retrieval_but_call_cap_counts_it(self):
        self.store.reserve_api(self.batch, "fixture", "paid", ".001")
        set_limits(self.store, {"daily_api_usd": ".0006", "daily_api_calls": 2})
        self.store.reserve_api(self.batch, "search_result", "paid-result", "0")
        with self.assertRaises(OperatorLimitDeferred):
            self.store.reserve_api(self.batch, "search_result", "next-result", "0")

    def test_daily_window_does_not_erase_lifetime_usage_or_raise_historical_money_cap(self):
        call, _ = self.store.reserve_api(self.batch, "fixture", "yesterday", ".09")
        with self.store.transaction():
            self.store.db.execute("UPDATE api_calls SET created_at='2026-01-01T00:00:00+00:00' WHERE id=?", (call["id"],))
        set_limits(self.store, {"daily_api_usd": "1"})
        self.assertEqual(limit_status(self.store)["daily_usage"]["committed_microusd"], 0)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 90000)
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(self.batch, "fixture", "new", ".02")

    def test_pause_is_a_checkpoint_control_and_does_not_fabricate_refusals_in_an_active_batch(self):
        agency = self.store.agency("https://agency.example/", "Fixture")
        task = self.store.enqueue(self.batch, agency, "https://agency.example/", "agency")
        self.store.db.commit()
        set_limits(self.store, {"paused": True})
        self.store.reserve_get(self.batch, task, "https://agency.example/")
        self.store.reserve_api(self.batch, "fixture", "new", "0")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks")["n"], 1)
        self.assertEqual(self.store.api_totals()["calls"], 1)
        self.assertTrue(get_limits(self.store)["paused"])
        set_limits(self.store, {"paused": False})
        self.assertFalse(get_limits(self.store)["paused"])

    def test_managed_campaign_allowance_is_shared_by_its_children_and_independent_of_old_calls(self):
        old, _ = self.store.reserve_api(self.batch, "fixture", "legacy", "0")
        self.assertEqual(old["id"], 1)
        config = {**configuration(), "max_api_calls": 2, "managed_campaign_id": "0123456789ab", "managed_api_call_allowance": 2}
        first = self.store.create_batch(config, source="import")
        second = self.store.create_batch(config, source="import")
        self.store.reserve_api(first, "fixture", "first", "0")
        self.store.reserve_api(second, "fixture", "second", "0")
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(first, "fixture", "third", "0")
        self.assertEqual(self.store.api_totals()["calls"], 3)
        self.assertEqual(self.store.api_call_limit(self.batch), 20)

    def test_invalid_limit_payload_never_changes_the_previous_policy(self):
        before = get_limits(self.store)
        for data in ({"daily_api_calls": True}, {"daily_api_usd": "NaN"}, {"max_pages_per_site": 21}, {"paused": "false"}, {"api_totals": 0}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                set_limits(self.store, data)
        self.assertEqual(get_limits(self.store), before)

    def test_public_http_concurrency_defaults_for_old_settings_and_persists_with_audit(self):
        self.assertEqual(get_limits(self.store)["public_http_concurrency"], 1)
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata(key,value) VALUES ('operator_limits',?)",
                                  (json.dumps({"daily_api_calls": 12, "paused": False}),))
        self.assertEqual(get_limits(self.store)["public_http_concurrency"], 1)
        limits = set_limits(self.store, {"public_http_concurrency": 2})
        self.assertEqual(limits["public_http_concurrency"], 2)
        self.assertEqual(limits["daily_api_calls"], 12)
        with Store(self.path, readonly=True) as reopened:
            self.assertEqual(get_limits(reopened), limits)
        audit = json.loads(self.store.one("SELECT value FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["value"])
        self.assertEqual(audit["limits"]["public_http_concurrency"], 2)
        self.assertEqual(audit["actor"], "owner_web_ui")

    def test_public_http_concurrency_requires_an_integer_from_one_to_four(self):
        retained = set_limits(self.store, {"public_http_concurrency": 2})
        audit_count = self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["n"]
        for value in (True, False, 0, -1, 5, "2", 2.0, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                set_limits(self.store, {"public_http_concurrency": value})
            self.assertEqual(get_limits(self.store), retained)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["n"], audit_count)
        self.assertEqual(set_limits(self.store, {"public_http_concurrency": 4})["public_http_concurrency"], 4)

    def test_page_ceiling_twenty_preserves_other_limits_and_existing_batches(self):
        before = get_limits(self.store)
        batch = self.store.batch(self.batch)
        totals = self.store.api_totals()
        changed = set_limits(self.store, {"max_pages_per_site": 20})
        self.assertEqual(changed["max_pages_per_site"], 20)
        self.assertEqual({k: v for k, v in changed.items() if k != "max_pages_per_site"},
                         {k: v for k, v in before.items() if k != "max_pages_per_site"})
        self.assertEqual(self.store.batch(self.batch), batch)
        self.assertEqual(self.store.api_totals(), totals)
        audit_count = self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["n"]
        for value in (0, 21, True, "20", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                set_limits(self.store, {"max_pages_per_site": value})
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'operator_limits_audit:%'")["n"], audit_count)

    def test_public_http_concurrency_changes_no_call_registry_or_existing_batch_budget(self):
        agency = self.store.agency("https://agency.example/", "Fixture")
        task = self.store.enqueue(self.batch, agency, "https://agency.example/", "agency")
        self.store.db.commit()
        self.store.reserve_get(self.batch, task, "https://agency.example/")
        self.store.reserve_api(self.batch, "fixture", "existing", ".0006")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in ("api_calls", "http_calls", "batches", "tasks")}
        limits = set_limits(self.store, {"daily_api_usd": ".01", "daily_api_calls": 100, "public_http_concurrency": 2})
        set_limits(self.store, {"public_http_concurrency": 4})
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)
        current = get_limits(self.store)
        self.assertEqual(current["daily_api_usd"], limits["daily_api_usd"])
        self.assertEqual(current["daily_api_calls"], 100)


if __name__ == "__main__":
    unittest.main()
