"""Discovery profiles remain finite, priced, authenticated and queue-only."""
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from wp_public_triage.dataforseo import FIXED_FR_QUERY
from wp_public_triage.corpus_expansion import _child, create_plan
from wp_public_triage.management import _save, create_campaign, get_job, list_jobs
from wp_public_triage.management_worker import _dispatch, _new_campaign
from wp_public_triage.pipeline import submit_standard_queries
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import Store
from wp_public_triage.tests import test_management_http as http_baseline


class ProfileManagementTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        network.start()
        self.addCleanup(network.stop)

    def profile(self, **changes):
        return create_campaign(self.store, {"name": "Secteur national de fixture",
            "channel": "profile", "profile": "sector", "activity": "camping", **changes})

    def plan(self, plan_id):
        row = self.store.one("SELECT value FROM metadata WHERE key=?", ("corpus_expansion:" + plan_id,))
        return json.loads(row["value"])

    def assert_no_collection(self, *, batches=0):
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], batches)

    def test_legacy_channels_keep_their_geographic_steps_and_require_a_city(self):
        agency = create_campaign(self.store, {"name": "Agences", "channel": "agency", "cities": ["Lyon"]})
        business = create_campaign(self.store, {"name": "Métier", "channel": "business",
            "activity": "camping", "cities": ["Lyon", "Paris"]})
        self.assertEqual(agency["payload"]["steps"], [
            {"kind": "search", "cities": ["Lyon"]}, {"kind": "grow", "from_step": 0}])
        self.assertEqual(business["payload"]["steps"], [
            {"kind": "business", "city": "Lyon", "activity": "camping"},
            {"kind": "business", "city": "Paris", "activity": "camping"}])
        for channel in ("agency", "business"):
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                create_campaign(self.store, {"name": "Sans ville", "channel": channel, "activity": "camping"})
        self.assert_no_collection()

    def test_national_sector_has_exact_plain_queries_and_keeps_default_page_limit(self):
        set_limits(self.store, {"max_pages_per_site": 20})
        job = self.profile()
        requests = [step["discovery_request"] for step in job["payload"]["steps"]]
        self.assertEqual([request["query"] for request in requests], ["camping site officiel", "camping contact"])
        self.assertTrue(all(request["city"] is None for request in requests))
        self.assertTrue(all(step["kind"] == "business" for step in job["payload"]["steps"]))
        self.assertEqual(job["payload"]["limits"]["pages_per_site"], 5)
        self.assertEqual(self.profile(name="Parcours étendus", limits={"pages_per_site": 20})["payload"]["limits"]["pages_per_site"], 20)
        for pages in (0, 21, True, "20"):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.profile(limits={"pages_per_site": pages})
        self.assert_no_collection()

    def test_function_profile_without_sector_keeps_activity_unknown_until_observed(self):
        job = self.profile(profile="booking", activity=None, cities=[])
        for step in job["payload"]["steps"]:
            self.assertIsNone(step["discovery_request"]["activity"])
            self.assertIsNone(step["discovery_request"]["city"])
            self.assertEqual(step["activity"], "activité à qualifier")
            self.assertNotIn("activité à qualifier", step["discovery_request"]["query"])
        self.assert_no_collection()

    def test_optional_cities_are_deduplicated_and_stay_bounded_to_twelve_inputs(self):
        job = self.profile(cities=["Lyon", "Paris", "lyon"])
        requests = [step["discovery_request"] for step in job["payload"]["steps"]]
        self.assertEqual(len(requests), 4)
        self.assertEqual({request["city"] for request in requests}, {"Lyon", "Paris"})
        self.assertTrue(all(request["query"].endswith(" " + request["city"]) for request in requests))
        twelve = ["Lyon", "Paris", "Lille", "Nice", "Nantes", "Brest", "Rouen", "Dijon", "Tours", "Caen", "Rennes", "Reims"]
        self.assertEqual(len(self.profile(cities=twelve)["payload"]["steps"]), 24)
        for cities in (twelve + ["Metz"], ["Lyon"] * 13, "Lyon", ["https://example.com/"]):
            with self.subTest(cities=cities), self.assertRaises(ValueError):
                self.profile(cities=cities)
        self.assert_no_collection()

    def test_php_profile_is_the_fixed_priced_probe_and_rejects_scope_changes(self):
        job = self.profile(profile="public_php_fr", activity=None)
        self.assertEqual(len(job["payload"]["steps"]), 1)
        request = job["payload"]["steps"][0]["discovery_request"]
        self.assertEqual((request["query"], request["query_key"]), (FIXED_FR_QUERY, "undefined_key_fr"))
        for changes in ({"activity": "camping"}, {"activity": []}, {"cities": ["Lyon"]}, {"query": "site:example.com"},
                        {"queries": [FIXED_FR_QUERY]}, {"search_preset": "undefined_key_fr"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.profile(**{"profile": "public_php_fr", "activity": None, **changes})
        self.assert_no_collection()

    def test_unrecognized_profiles_free_operators_and_secret_fields_never_queue_work(self):
        for changes in ({"profile": "unknown"}, {"profile": None}, {"profile": []}, {"activity": None}, {"activity": []},
                        {"activity": "camping site:.fr"}, {"activity": 'camping "WordPress"'},
                        {"activity": "camping OR hotel"}, {"api_key": "synthetic-private-value"},
                        {"query": "camping site officiel"}, {"append_city": False}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.profile(**changes)
        self.assertEqual(list_jobs(self.store)["total"], 0)
        self.assert_no_collection()

    def test_idempotent_replay_returns_same_completed_scope_without_spending(self):
        first = self.profile(idempotency_key="sector-fixture-1")
        with self.store.transaction():
            first["state"] = "complete"
            _save(self.store, first)
        set_limits(self.store, {"max_gets_per_campaign": 1})
        replay = self.profile(idempotency_key="sector-fixture-1")
        self.assertEqual((replay["id"], replay["state"]), (first["id"], "complete"))
        with self.assertRaises(ValueError):
            self.profile(activity="traiteur", idempotency_key="sector-fixture-1")
        self.assertEqual(list_jobs(self.store)["total"], 1)
        self.assert_no_collection()

    def test_worker_persists_exact_queries_and_shared_caps_without_agency_relations(self):
        job = self.profile(limits={"max_api_calls": 17, "max_gets": 11, "max_seconds": 30, "task_seconds": 7})
        plan_id = _new_campaign(self.store, job)
        self.assertEqual(_new_campaign(self.store, get_job(self.store, job["id"])), plan_id)
        manifest = self.plan(plan_id)
        self.assertEqual(manifest["max_api_calls"], 17)
        self.assertEqual(len(manifest["steps"]), 2)
        configs = []
        for step in manifest["steps"]:
            self.assertEqual(step["kind"], "business")
            batch = self.store.batch(step["batch_id"])
            self.assertEqual(batch["source"], "business")
            config = batch["config"]
            configs.append(config)
            self.assertFalse(config["append_city"])
            self.assertEqual(config["geography_policy"], "search_scope_not_observed_location")
            self.assertEqual((config["max_gets"], config["max_seconds"], config["task_seconds"]), (11, 30, 7))
            self.assertEqual((config["managed_campaign_id"], config["managed_api_call_allowance"]), (plan_id, 17))
        self.assertEqual([config["queries"] for config in configs], [["camping site officiel"], ["camping contact"]])
        self.assert_no_collection(batches=2)

    def test_worker_keeps_php_connector_flags_instead_of_an_ordinary_business_query(self):
        job = self.profile(profile="public_php_fr", activity=None)
        manifest = self.plan(_new_campaign(self.store, job))
        self.assertEqual(len(manifest["steps"]), 1)
        config = self.store.batch(manifest["steps"][0]["batch_id"])["config"]
        self.assertEqual(config["queries"], [FIXED_FR_QUERY])
        self.assertEqual(config["search_preset"], "undefined_key_fr")
        self.assertEqual(config["error_query_key"], "undefined_key_fr")
        self.assertEqual(config["direct_discovery_kind"], "public-error-search-1")
        self.assertFalse(config["append_city"])
        self.assert_no_collection(batches=1)

    def test_legacy_business_ignores_equivalent_profile_children_when_selecting_a_parent(self):
        profile_plan = self.plan(_new_campaign(self.store, self.profile(cities=["Lyon"])))
        profile_configs = {step["batch_id"]: self.store.batch(step["batch_id"])["config"]
                           for step in profile_plan["steps"]}
        legacy_plan_id = create_plan(self.store, [{"kind": "business", "city": "Lyon", "activity": "camping"}])
        legacy_plan = self.plan(legacy_plan_id)
        child = _child(self.store, legacy_plan, 0)
        self.assertNotIn(child, profile_configs)
        self.assertFalse(legacy_plan["steps"][0]["adopted_existing"])
        batch = self.store.batch(child)
        self.assertEqual(batch["source"], "business")
        self.assertEqual(batch["config"]["queries"], ["camping Lyon site officiel"])
        self.assertNotIn("discovery_profile_kind", batch["config"])
        for batch_id, config in profile_configs.items():
            self.assertEqual(self.store.batch(batch_id)["config"], config)
        self.assert_no_collection(batches=3)

    def test_generic_presubmit_refuses_a_mutated_profile_before_account_or_ledger(self):
        manifest = self.plan(_new_campaign(self.store, self.profile()))
        batch_id = manifest["steps"][0]["batch_id"]
        config = self.store.batch(batch_id)["config"]
        config["queries"] = ["unrelated keyword changed after validation"]
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (json.dumps(config), batch_id))
        client = Mock()
        client.account.side_effect = AssertionError("Invalid scope must not reach the provider")
        client.submit_search.side_effect = AssertionError("Invalid scope must not submit a search")
        with self.assertRaises(ValueError):
            submit_standard_queries(self.store, batch_id, client)
        client.account.assert_not_called()
        client.submit_search.assert_not_called()
        self.assertIsNone(self.store.batch(batch_id)["active_started_at"])
        self.assert_no_collection(batches=2)

    def test_dispatch_adopts_prepared_business_children_at_one_bounded_checkpoint(self):
        for profile in ("sector", "public_php_fr"):
            with self.subTest(profile=profile):
                job = self.profile(profile=profile, activity="camping" if profile == "sector" else None)
                client = object()
                def stub_run(store, campaign_id, **kwargs):
                    manifest = self.plan(campaign_id)
                    self.assertTrue(all(step["kind"] == "business" and step["batch_id"] for step in manifest["steps"]))
                    self.assertIs(kwargs["client"], client)
                    self.assertEqual(kwargs["stop_after_steps"], 1)
                    return {**manifest, "state": "pending"}
                with patch("wp_public_triage.corpus_expansion.run_plan", side_effect=stub_run) as runner, \
                     patch("wp_public_triage.provider_lane.prepare_provider_job", return_value={"phase":"ready"}):
                    result = _dispatch(self.store, job, lambda _: client, lambda _: None)
                runner.assert_called_once()
                self.assertEqual(result["state"], "pending")
                self.assertEqual(result["steps_finished"], 0)
        self.assert_no_collection(batches=3)


class ProfileManagementHTTPTests(unittest.TestCase):
    # Share the existing local-server fixture without importing its test cases.
    stop = http_baseline.ManagementHTTPTests.stop
    request = http_baseline.ManagementHTTPTests.request

    def setUp(self):
        http_baseline.ManagementHTTPTests.setUp(self)
        transport = patch("wp_public_triage.dataforseo._http_request", side_effect=AssertionError("No provider request"))
        transport.start()
        self.addCleanup(transport.stop)

    def assert_readonly(self):
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)
            for table in ("http_calls", "observations", "batches"):
                self.assertEqual(store.one("SELECT COUNT(*) n FROM " + table)["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'management_job:%'")["n"], 0)

    def test_catalogue_and_national_preview_are_authenticated_readonly_and_do_not_read_keys(self):
        path = "/api/manage/discovery-profiles"
        self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(self.request(path, Host="foreign.example")[0], 403)
        self.assertEqual(self.request(path, Host="scanner.example", Origin="https://foreign.example")[0], 403)
        with patch("wp_public_triage.provider_settings.provider_credentials", side_effect=AssertionError("No credential read")), \
             patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not mutate")):
            status, headers, raw = self.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            catalogue = json.loads(raw)
            ids = {profile["id"] for profile in catalogue["profiles"]}
            self.assertTrue({"sector", "booking", "public_php_fr"} <= ids)
            status, _, raw = self.request(path + "?" + urlencode({"profile": "sector", "activity": "camping"}))
        self.assertEqual(status, 200)
        preview = json.loads(raw)["preview"]
        self.assertEqual(preview["queries"], ["camping site officiel", "camping contact"])
        self.assertEqual(preview["query_count"], 2)
        self.assertEqual(Decimal(preview["nominal_cost_usd"]), Decimal("0.0012"))
        self.assertNotIn(b"owner-password", raw)
        self.assertNotIn(self.server.csrf_token.encode(), raw)
        self.assert_readonly()

    def test_preview_prices_fixed_probe_and_deduplicated_cities_without_submitting(self):
        path = "/api/manage/discovery-profiles?"
        cases = [([("profile", "public_php_fr")], [FIXED_FR_QUERY], Decimal("0.003")),
                 ([("profile", "booking")], None, Decimal("0.0012")),
                 ([("profile", "sector"), ("activity", "camping"), ("city", "Lyon"),
                   ("city", "Paris"), ("city", "lyon")], None, Decimal("0.0024"))]
        for params, queries, cost in cases:
            with self.subTest(params=params):
                status, _, raw = self.request(path + urlencode(params))
                self.assertEqual(status, 200)
                preview = json.loads(raw)["preview"]
                self.assertEqual(Decimal(preview["nominal_cost_usd"]), cost)
                self.assertEqual(preview["query_count"], len(preview["queries"]))
                if queries is not None:
                    self.assertEqual(preview["queries"], queries)
                self.assertTrue(preview["cost_notice"])
        self.assert_readonly()

    def test_malformed_preview_scope_is_rejected_without_jobs_or_provider_usage(self):
        path = "/api/manage/discovery-profiles?"
        cases = ["profile=unknown", "profile=sector", "profile=sector&activity=camping+site%3A.fr",
                 "profile=sector&activity=camping+site%253A.fr",
                 "profile=public_php_fr&city=Lyon", "profile=sector&activity=camping&query=site%3A.fr",
                 "profile=booking&profile=sector", "profile=sector&activity=camping&activity=hotel",
                 urlencode([("profile", "sector"), ("activity", "camping")] + [("city", "Lyon")] * 13)]
        for query in cases:
            with self.subTest(query=query):
                self.assertEqual(self.request(path + query)[0], 400)
        self.assert_readonly()

    def test_profile_post_requires_csrf_and_replays_one_queued_job_without_collection(self):
        payload = {"name": "Campings nationaux", "channel": "profile", "profile": "sector",
                   "activity": "camping", "idempotency_key": "http-sector-fixture"}
        path = "/api/manage/campaigns"
        self.assertEqual(self.request(path, payload, auth=False)[0], 401)
        self.assertEqual(self.request(path, payload, csrf=False)[0], 403)
        with patch.object(self.server, "start_refresh", side_effect=AssertionError("Only queue work")):
            first = self.request(path, payload)
            second = self.request(path, payload)
        self.assertEqual((first[0], second[0]), (202, 202))
        first_job, second_job = json.loads(first[2])["result"], json.loads(second[2])["result"]
        self.assertEqual(first_job["id"], second_job["id"])
        self.assertEqual(first_job["state"], "queued")
        with Store(self.db, readonly=True) as store:
            self.assertEqual(list_jobs(store)["total"], 1)
            self.assertEqual(store.api_totals()["calls"], 0)
            for table in ("http_calls", "observations", "batches", "relations"):
                self.assertEqual(store.one("SELECT COUNT(*) n FROM " + table)["n"], 0)


if __name__ == "__main__":
    unittest.main()
