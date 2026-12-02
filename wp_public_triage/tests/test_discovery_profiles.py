"""Finite national search profiles preserve paid scope and independent evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import _business_batch, business_configuration, business_report, run_business
from wp_public_triage.dataforseo import DataForSEOClient, FIXED_FR_QUERY, standard_search_cost
from wp_public_triage.discovery_profiles import (
    VERSION, build_profile_requests, discovery_profile_configuration,
    is_discovery_profile_search, profile_catalog, validate_discovery_profile_configuration,
)
from wp_public_triage.storage import Store, now
from wp_public_triage.tests.test_business import BusinessClient, fixture_identity
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


class ProfileConfigurationTests(unittest.TestCase):
    def test_catalog_distinguishes_plain_queries_from_the_fixed_paid_operator_probe(self):
        profiles = {profile["id"]: profile for profile in profile_catalog()}
        self.assertEqual(set(profiles), {"sector", "booking", "quote", "online_order", "membership", "ecommerce", "public_php_fr"})
        for key, profile in profiles.items():
            if key == "public_php_fr":
                self.assertEqual(profile["engine"], "public_error")
                self.assertFalse(profile["supports_cities"])
                self.assertEqual(profile["query_count"], 1)
                self.assertEqual(profile["nominal_query_usd"], "0.003")
            else:
                self.assertEqual(profile["engine"], "business")
                self.assertEqual(profile["query_count"], 2)
                self.assertEqual(profile["nominal_query_usd"], str(standard_search_cost()))

    def test_sector_is_national_without_an_implicit_city_or_country_in_keyword(self):
        requests = build_profile_requests("sector", "couvreur")
        self.assertEqual([request["query"] for request in requests], ["couvreur site officiel", "couvreur contact"])
        for request in requests:
            config = discovery_profile_configuration(request, max_api_calls=50)
            self.assertEqual(config["city"], "France")
            self.assertIsNone(config["profile_city"])
            self.assertFalse(config["append_city"])
            self.assertEqual(config["max_api_calls"], 50)
            self.assertEqual(config["geography_policy"], "search_scope_not_observed_location")
            self.assertTrue(is_discovery_profile_search(config))
            task = DataForSEOClient._search_payload(config["queries"][0], config["city"], "France", "fr", append_city=False)[0]
            self.assertEqual(task["keyword"], request["query"])
            self.assertEqual(task["location_name"], "France")

    def test_optional_cities_are_normalized_deduplicated_and_never_implicitly_appended(self):
        first = build_profile_requests("booking", "camping", ["Vannes", "Lyon", "lyon"])
        second = build_profile_requests("booking", "camping", ["Lyon", "Vannes"])
        self.assertEqual(first, second)
        self.assertEqual(len(first), 4)
        self.assertEqual({request["city"] for request in first}, {"Lyon", "Vannes"})
        for request in first:
            config = discovery_profile_configuration(request)
            self.assertFalse(config["append_city"])
            self.assertEqual(config["city"], request["city"])
            self.assertTrue(config["queries"][0].endswith(" " + request["city"]))
        self.assertEqual(build_profile_requests("sector", "camping", ["France"]),
                         build_profile_requests("sector", "camping"))

    def test_functions_do_not_claim_an_activity_or_cms_from_the_query(self):
        for profile in ["booking", "quote", "online_order", "membership", "ecommerce"]:
            config = discovery_profile_configuration(build_profile_requests(profile)[0])
            self.assertEqual(config["activity"], "activité à qualifier")
            self.assertIsNone(config["profile_activity"])
            self.assertNotIn("cms", config)
            self.assertNotIn("wordpress", config)
        training = build_profile_requests("membership", "organisme de formation")
        self.assertTrue(all("association" not in request["query"] for request in training))
        self.assertTrue(all(request["query"].startswith("organisme de formation ") for request in training))

    def test_fixed_error_profile_uses_existing_exact_scope_and_refuses_extra_parameters(self):
        request = build_profile_requests("public_php_fr")[0]
        self.assertEqual(request["kind"], "error_search")
        self.assertEqual(request["query_key"], "undefined_key_fr")
        self.assertEqual(request["query"], FIXED_FR_QUERY)
        config = discovery_profile_configuration(request, max_api_calls=12)
        self.assertEqual(config["search_preset"], "undefined_key_fr")
        self.assertEqual(config["queries"], [FIXED_FR_QUERY])
        self.assertEqual(config["max_api_calls"], 12)
        self.assertFalse(is_discovery_profile_search(config))
        for options in ({"cities": ["Lyon"]}, {"activity": "camping"}, {"activity": []}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build_profile_requests("public_php_fr", **options)

    def test_plain_scopes_reject_operators_encoded_forms_and_unbounded_input(self):
        for activity in [None, "", "site:.fr", '"camping"', "site%3A.fr", "site％3A.fr", "site：.fr",
                         "a\nLyon", "a\u200b", "x" * 101, "camping OR hotel", "camping -hotel", [], True]:
            with self.subTest(activity=activity), self.assertRaises(ValueError):
                build_profile_requests("sector", activity)
        for cities in ["Lyon", ["site%3A.fr"], ["site％3A.fr"], ["Lyon\nParis"], ["France", "Lyon"],
                       ["Lyon"] * 13, [None]]:
            with self.subTest(cities=cities), self.assertRaises(ValueError):
                build_profile_requests("booking", cities=cities)
        for profile in ["unknown", None, [], 1]:
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                build_profile_requests(profile)

    def test_saved_request_and_configuration_cannot_silently_change_paid_keyword(self):
        original = build_profile_requests("booking")[0]
        for change in [{"query": "site:.fr"}, {"kind": "business"}, {"query_key": "unknown"},
                       {"city": "Lyon"}, {"api_key": "secret"}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                discovery_profile_configuration({**original, **change})
        config = discovery_profile_configuration(original)
        for change in [{"queries": ["other"]}, {"append_city": True}, {"profile_city": "Lyon"},
                       {"country": "Belgium"}, {"language": "en"}, {"search_preset": "undefined_key_fr"},
                       {"search_city_by_query": {original["query"]: "Lyon"}}, {"activity": "invented"},
                       {"profile_query_key": "invented"}, {"discovery_profile_kind": "unknown"}]:
            mutated = {**config, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_discovery_profile_configuration(mutated)
            self.assertFalse(is_discovery_profile_search(mutated))
        lowered = {**config, "max_gets": 1, "max_seconds": 1, "task_seconds": 1, "max_api_calls": 1}
        self.assertTrue(is_discovery_profile_search(lowered))
        self.assertFalse(is_discovery_profile_search(business_configuration()))


class ProfileBusinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No live sockets"))
        network.start(); self.addCleanup(network.stop)
        self.url = "https://independent.example/"

    def batch(self, profile="sector", activity="plombier", city=None):
        request = build_profile_requests(profile, activity, [city] if city else None)[0]
        config = discovery_profile_configuration(request)
        config["poll_seconds"] = 0
        return self.store.create_batch(config, source="business"), request

    def test_exact_national_query_provenance_no_location_or_wordpress_inference_and_resume(self):
        batch, request = self.batch("ecommerce", None)
        class ProfileClient(BusinessClient):
            submitted = []
            def submit_search(client, query, *, city, append_city):
                self.assertEqual(city, "France")
                self.assertIs(append_city, False)
                client.submitted.append(query)
                return super(ProfileClient, client).submit_search(query, city=city)
        client = ProfileClient(items=[{"url": self.url, "title": "WordPress WooCommerce boutique", "rank": 1},
                                      {"url": "https://pagesjaunes.fr/pros/123", "title": "Annuaire", "rank": 2}])
        collector = FakeCollector({self.url: html_page(self.url, '<h1>Maison Acme</h1><p>Une boutique indépendante.</p>', fetched_at=now())})
        result = run_business(self.store, batch, client=client, collector=collector, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(client.submitted, [request["query"]])
        report = business_report(self.store, batch)
        self.assertEqual(len(report["targets"]), 1)
        target = report["targets"][0]
        self.assertEqual(target["discoveries"][0]["query"], request["query"])
        self.assertEqual(target["discoveries"][0]["source"], "dataforseo")
        self.assertEqual(target["qualification"]["location_state"], "unknown")
        self.assertFalse(target["qualification"]["qualified"])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM relations')["n"], 0)
        analyses = self.store.rows('SELECT result_json FROM technical_analyses')
        self.assertTrue(analyses)
        self.assertTrue(all(json.loads(row["result_json"])["cms"].get("name") != "WordPress" for row in analyses))
        totals = self.store.api_totals()
        run_business(self.store, batch, client=client, collector=collector, progress=lambda _: None)
        self.assertEqual(client.submitted, [request["query"]])
        self.assertEqual(self.store.api_totals(), totals)

    def test_country_scope_never_turns_a_country_mention_into_a_city_of_establishment(self):
        batch, _ = self.batch()
        identity = fixture_identity(self.url, "", city="France", activity="plombier")
        collector = FakeCollector({self.url: html_page(self.url, '<h1>Entreprise Acme</h1>', fetched_at=now()),
                                   "https://artisan.example/contact/": html_page("https://artisan.example/contact/", "", fetched_at=now()),
                                   "https://artisan.example/mentions-legales/": html_page("https://artisan.example/mentions-legales/", "", fetched_at=now())})
        identity["qualification_links"] = []
        class ProfileClient(BusinessClient):
            def submit_search(client, query, *, city, append_city):
                return super(ProfileClient, client).submit_search(query, city=city)
        with patch("wp_public_triage.business.extract_business", return_value=identity):
            run_business(self.store, batch, client=ProfileClient(items=[{"url": self.url, "title": "Entreprise", "rank": 1}]),
                         collector=collector, progress=lambda _: None)
        target = business_report(self.store, batch)["targets"][0]
        observed = target["assessments"][0]["result"]
        self.assertEqual(observed["location_state"], "unknown")
        self.assertEqual(observed["address_evidence"], [])
        self.assertTrue(observed["other_address_evidence"])
        self.assertFalse(observed["qualified"])

    def test_corrupt_profile_batch_is_rejected_before_provider_or_collection(self):
        batch, _ = self.batch()
        config = self.store.batch(batch)["config"]
        config["queries"] = ["site:.fr"]
        with self.store.transaction():
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (json.dumps(config), batch))
        with self.assertRaises(ValueError):
            _business_batch(self.store, batch)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')["n"], 0)

    def test_national_profile_preserves_an_explicitly_ambiguous_location(self):
        batch, _ = self.batch()
        identity = fixture_identity(self.url, "", city="France", activity="plombier")
        identity.update(location_state="ambiguous", qualification_links=[])
        class ProfileClient(BusinessClient):
            def submit_search(client, query, *, city, append_city):
                return super(ProfileClient, client).submit_search(query, city=city)
        with patch("wp_public_triage.business.extract_business", return_value=identity):
            run_business(self.store, batch, client=ProfileClient(items=[{"url": self.url, "title": "Entreprise", "rank": 1}]),
                         collector=FakeCollector({self.url: html_page(self.url, '<h1>Acme</h1>', fetched_at=now())}), progress=lambda _: None)
        target = business_report(self.store, batch)["targets"][0]
        self.assertEqual(target["qualification"]["location_state"], "ambiguous")
        self.assertFalse(target["qualification"]["qualified"])


if __name__ == "__main__":
    unittest.main()
