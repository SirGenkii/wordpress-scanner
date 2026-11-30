"""Direct-business pipeline: source, bounds, identity and shared provenance.

All remote calls are fixtures. Identity parsing has its own separate regressions.
"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import IDENTITY_VERSION, business_configuration, business_report, business_selection, reextract_business, run_business
from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.storage import BudgetExceeded, Store, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


URL = "https://artisan.example/"
SECOND = "https://artisan-b.example/"
TASK = "business-standard-task"


class BusinessClient:
    timeout = 30

    def __init__(self, items=None, failure=False):
        self.items = items if items is not None else [{"url": URL, "title": "Résultat candidat Lyon", "rank": 1}]
        self.failure = failure
        self.accounts = self.submissions = self.polls = self.reads = 0

    def account(self):
        self.accounts += 1
        return {"cost_usd": "0", "balance_usd": "1"}

    def submit_search(self, query, *, city):
        self.submissions += 1
        if self.failure:
            raise ProviderError("Soumission de fixture interrompue", indeterminate=True)
        return {"cost_usd": "0.0006", "task_id": TASK, "state": "submitted"}

    def pending_tasks_ready(self):
        self.polls += 1
        return {"cost_usd": "0", "task_ids": [TASK]}

    def get_search(self, task_id):
        self.reads += 1
        return {"cost_usd": "0", "task_id": TASK, "state": "done", "items": self.items}


def pages_for(*urls):
    pages = {}
    for url in urls:
        for path in ("", "contact/", "mentions-legales/"):
            exact = url + path
            pages[exact] = html_page(exact, '<h1>Plomberie Acme</h1><p>Entreprise de plomberie.</p><address>12 rue Exemple, 69002 Lyon</address>', fetched_at=now())
    return pages


def fixture_identity(url, html, *, city, activity):
    return {"name": "Plomberie Acme", "identity_state": "observed",
            "identity_evidence": [{"kind": "name", "source_url": url, "locator": "h1", "excerpt": "Plomberie Acme"}],
            "activity_state": "observed", "activity_evidence": [{"kind": "offer", "source_url": url, "locator": "p", "excerpt": "Entreprise de plomberie"}],
            "location_state": "address_observed", "address_evidence": [{"kind": "address", "source_url": url, "locator": "address", "excerpt": "12 rue Exemple, 69002 Lyon"}],
            "service_area_evidence": [], "qualification_links": [
                {"url": URL + "contact/", "locator": "a[1]"}, {"url": URL + "mentions-legales/", "locator": "a[2]"}],
            "coverage": {"limits_reached": [], "rendered": False}, "limitations": []}


class BusinessPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in business fixtures"))
        self.network.start()
        self.identity = patch("wp_public_triage.business.extract_business", side_effect=fixture_identity)
        self.identity.start()

    def tearDown(self):
        self.identity.stop()
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def batch(self, **overrides):
        return self.store.create_batch({**business_configuration(), "poll_seconds": 0, **overrides}, source="business")

    def run_fixture(self, batch, pages=None, client=None, **options):
        return run_business(self.store, batch, client or BusinessClient(), FakeCollector(pages if pages is not None else pages_for(URL)), progress=lambda _: None, **options)

    def test_configuration_is_one_standard_query_with_explicit_bounds(self):
        config = business_configuration(city="Lyon", activity="plombier")
        self.assertEqual(config["queries"], ["plombier Lyon"])
        self.assertEqual(config["search_mode"], "standard")
        self.assertEqual(config["poll_seconds"], 120)
        self.assertEqual(config["max_businesses"], 10)
        self.assertEqual(config["max_business_pages"], 3)
        for activity in (None, "", "a" * 101, "plombier\nLyon"):
            with self.subTest(activity=activity), self.assertRaises(ValueError):
                business_configuration(activity=activity)
        with self.assertRaises(ValueError):
            business_configuration(max_cost_usd="0.11")

    def test_discovery_identity_sources_and_cms_use_common_corpus_without_agency_claims(self):
        batch = self.batch()
        result = self.run_fixture(batch)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(result["api_global"]["calls"], 4)
        self.assertEqual(result["api_global"]["committed_microusd"], 600)
        report = business_report(self.store, batch)
        self.assertEqual(report["summary"]["qualified_targets"], 1)
        target = report["targets"][0]
        self.assertEqual(target["qualification"]["name"], "Plomberie Acme")
        self.assertEqual(len(target["assessments"]), 3)
        self.assertEqual(target["discoveries"][0]["query"], "plombier Lyon")
        self.assertEqual(target["discoveries"][0]["source"], "dataforseo")
        for row in target["assessments"]:
            self.assertTrue(row["result"]["source_url"].startswith(URL))
            self.assertIsNotNone(row["result"]["source_observed_at"])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM claims")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM relations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM technical_analyses")["n"], 1)
        self.assertEqual(self.store.one("SELECT role FROM organizations")["role"], "business")

    def test_directory_social_editorial_and_engine_wrappers_are_preserved_but_not_seeded(self):
        items = [{"url": "https://www.pagesjaunes.fr/plombier/lyon", "title": "Plombiers à Lyon"},
                 {"url": "https://facebook.com/artisan", "title": "Artisan"},
                 {"url": "https://google.fr/goto?opaque", "title": "Entreprise à résoudre"},
                 {"url": "https://media.example/blog/plombier/", "title": "Comment choisir"},
                 {"url": "https://comparatif.example/", "title": "Les meilleurs plombiers à Lyon"},
                 {"url": URL, "title": "Plombier entreprise"}]
        batch = self.batch()
        self.run_fixture(batch, client=BusinessClient(items))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM discoveries")["n"], 6)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_targets")["n"], 1)
        self.assertEqual(business_selection(items[0]), "directory_candidate")
        self.assertEqual(business_selection(items[1]), "platform_candidate")
        self.assertEqual(business_selection(items[2]), "unresolved_redirect")

    def test_resume_after_checkpoint_reuses_search_and_finished_observations(self):
        batch = self.batch()
        client = BusinessClient()
        self.run_fixture(batch, client=client, stop_after=1)
        totals = self.store.api_totals()
        collector = FakeCollector(pages_for(URL))
        summary = run_business(self.store, batch, client, collector, progress=lambda _: None)
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertEqual(collector.calls, [URL + "contact/", URL + "mentions-legales/"])
        self.assertEqual(self.store.api_totals(), totals)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(client.reads, 1)
        count = self.store.one("SELECT COUNT(*) AS n FROM business_assessments")["n"]
        self.run_fixture(batch, pages={}, client=client)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_assessments")["n"], count)

    def test_indeterminate_paid_submit_is_not_repeated_and_reservation_survives(self):
        batch = self.batch()
        client = BusinessClient(failure=True)
        result = self.run_fixture(batch, client=client)
        self.assertEqual(result["batch"]["state"], "provider_error")
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)
        self.run_fixture(batch, client=client)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(self.store.api_totals()["calls"], 2)

    def test_same_site_already_agency_keeps_identity_lists_reviews_and_both_roles(self):
        agency_batch = self.store.create_batch(business_configuration(), source="import")
        with self.store.transaction():
            agency = self.store.agency(URL, "Nom agence antérieur")
            source_task = self.store.enqueue(agency_batch, agency, URL, "agency")
            page = html_page(URL, "<p>Observation antérieure</p>", fetched_at="2020-01-01T00:00:00+00:00")
            from wp_public_triage.pipeline import record_page
            obs = record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (source_task,)), page)
            relation = self.store.claim(agency, obs, {"url": URL, "state": "candidate", "source_url": URL})
        self.store.review(relation, "rejected", "Exclusion humaine conservée")
        before = self.store.rows("SELECT * FROM reviews")
        batch = self.batch()
        self.run_fixture(batch)
        target = business_report(self.store, batch)["targets"][0]
        self.assertEqual(target["organization_id"], agency)
        self.assertEqual(self.store.one("SELECT name,role FROM organizations WHERE id=?", (agency,)), {"name": "Nom agence antérieur", "role": "agency"})
        self.assertEqual({row["role"] for row in self.store.rows("SELECT role FROM organization_roles WHERE organization_id=?", (agency,))}, {"agency", "business"})
        self.assertEqual(self.store.rows("SELECT * FROM reviews"), before)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM relations")["n"], 1)

    def test_two_searches_share_site_identity_and_keep_all_discoveries(self):
        first = self.batch()
        self.run_fixture(first)
        second = self.batch(activity="plomberie", queries=["plomberie Lyon"])
        self.run_fixture(second, pages={})
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM sites")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM organizations")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_targets")["n"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM discoveries")["n"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_assessments")["n"], 6)

    def test_service_area_and_search_city_do_not_establish_local_address(self):
        def service_only(*args, **kwargs):
            result = fixture_identity(*args, **kwargs)
            result.update(location_state="service_area_only", address_evidence=[],
                          service_area_evidence=[{"kind": "area", "source_url": args[0], "excerpt": "Intervention à Lyon"}])
            return result
        with patch("wp_public_triage.business.extract_business", side_effect=service_only):
            result = self.run_fixture(self.batch())
        self.assertEqual(result["business"]["summary"]["qualified_targets"], 0)
        self.assertEqual(result["business"]["targets"][0]["location_state"], "service_area_only")

    def test_partial_and_blocked_pages_preserve_unknowns_and_do_not_expand(self):
        for extra in ({"truncated": True}, {"status": 403, "error": "Refus HTTP 403"}):
            with self.subTest(extra=extra):
                batch = self.batch()
                pages = {URL: html_page(URL, "<h1>Plomberie Acme</h1>", fetched_at=now(), **extra)}
                # Recent observations of another subtest must not supply this case.
                with patch("wp_public_triage.business._cached_page", return_value=None):
                    result = self.run_fixture(batch, pages=pages)
                target = result["business"]["targets"][0]
                self.assertFalse(target["qualified"])
                self.assertEqual(target["location_state"], "unknown")
                self.assertEqual(len(target["assessments"]), 1)
                self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=?", (batch,))["n"], 1)

    def test_shared_api_cap_prevents_more_search_without_resetting_database(self):
        batch = self.batch()
        for index in range(20):
            call, _ = self.store.reserve_api(batch, "fixture", str(index), "0")
            self.store.finish_api(call["id"], result={"cost_usd": "0"})
        client = BusinessClient()
        result = self.run_fixture(batch, pages={}, client=client)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(client.accounts, 0)
        self.assertEqual(self.store.api_totals()["calls"], 20)

    def test_explicit_expansion_cap_uses_the_same_global_money_ledger(self):
        old = self.batch()
        for index in range(20):
            call, _ = self.store.reserve_api(old, "fixture", str(index), "0")
            self.store.finish_api(call["id"], result={"cost_usd": "0"})
        config = {**business_configuration("Grenoble", max_api_calls=100), "poll_seconds": 0}
        batch = self.store.create_batch(config, source="business")
        client = BusinessClient()
        result = self.run_fixture(batch, client=client)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(client.submissions, 1)
        self.assertEqual(self.store.api_totals()["calls"], 24)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)
        self.assertEqual(self.store.api_call_limit(old), 20)
        self.assertEqual(self.store.api_call_limit(batch), 100)
        for value in (1001, True, 0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                business_configuration(max_api_calls=value)

    def test_insufficient_api_slots_never_submit_an_unrecoverable_paid_task(self):
        batch = self.batch()
        for index in range(18):
            call, _ = self.store.reserve_api(batch, "fixture", str(index), "0")
            self.store.finish_api(call["id"], result={"cost_usd": "0"})
        client = BusinessClient()
        result = self.run_fixture(batch, pages={}, client=client)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(client.accounts, 0)
        self.assertEqual(client.submissions, 0)
        self.assertEqual(self.store.api_totals()["calls"], 18)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 0)

    def test_already_submitted_task_can_spend_last_calls_on_free_retrieval(self):
        batch = self.batch()
        for operation, key, payload, estimate in (
            ("account", "account", {"cost_usd": "0", "balance_usd": "1"}, "0"),
            ("search_submit", "plombier Lyon", {"cost_usd": "0.0006", "task_id": TASK, "state": "submitted"}, "0.0006"),
        ):
            call, _ = self.store.reserve_api(batch, operation, key, estimate)
            self.store.finish_api(call["id"], result=payload)
        for index in range(16):
            call, _ = self.store.reserve_api(batch, "fixture", str(index), "0")
            self.store.finish_api(call["id"], result={"cost_usd": "0"})
        client = BusinessClient()
        result = self.run_fixture(batch, client=client)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(client.accounts, 0)
        self.assertEqual(client.submissions, 0)
        self.assertEqual(client.polls, 1)
        self.assertEqual(client.reads, 1)
        self.assertEqual(self.store.api_totals()["calls"], 20)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)

    def test_get_budget_is_persisted_and_resume_does_not_reset_it(self):
        batch = self.batch(max_gets=1)
        calls = []
        def counted(url, *, seconds, max_requests, before_request):
            calls.append(url)
            before_request(url)
            return pages_for(URL)[url]
        client = BusinessClient()
        first = run_business(self.store, batch, client, counted, progress=lambda _: None)
        self.assertEqual(first["batch"]["state"], "limited")
        self.assertEqual(calls, [URL])
        self.assertEqual(first["http_attempts"], 1)
        second = run_business(self.store, batch, client, counted, progress=lambda _: None)
        self.assertEqual(second["batch"]["state"], "limited")
        self.assertEqual(calls, [URL])
        self.assertEqual(second["http_attempts"], 1)
        self.assertEqual(client.submissions, 1)

    def test_elapsed_budget_is_not_renewed_by_resume(self):
        batch = self.batch(max_seconds=1)
        clock = [0.0]
        def slow(url, **kwargs):
            clock[0] = 2.0
            return pages_for(URL)[url]
        client = BusinessClient()
        with patch("wp_public_triage.business.time.monotonic", side_effect=lambda: clock[0]):
            result = run_business(self.store, batch, client, slow, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(result["batch"]["elapsed_seconds"], 2)
        with patch("wp_public_triage.business.time.monotonic", return_value=5.0):
            resumed = run_business(self.store, batch, client, FakeCollector({}), progress=lambda _: None)
        self.assertEqual(resumed["batch"]["state"], "limited")
        self.assertEqual(client.submissions, 1)

    def test_interrupted_running_task_recovers_without_new_search(self):
        batch = self.batch()
        client = BusinessClient()
        def interrupted(url, **kwargs):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_business(self.store, batch, client, interrupted, progress=lambda _: None)
        self.assertEqual(self.store.batch(batch)["state"], "interrupted")
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE kind='client'")["state"], "running")
        self.run_fixture(batch, client=client)
        self.assertEqual(self.store.batch(batch)["state"], "complete")
        self.assertEqual(client.submissions, 1)
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE kind='client'")["attempts"], 2)

    def test_page_and_business_limits_do_not_invent_coverage(self):
        items = [{"url": URL, "title": "Premier"}, {"url": SECOND, "title": "Second"}]
        batch = self.batch(max_businesses=1, max_business_pages=1)
        self.run_fixture(batch, pages={URL: pages_for(URL)[URL]}, client=BusinessClient(items))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM discoveries")["n"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_targets")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations")["n"], 1)

    def test_foreign_qualification_links_and_portfolios_never_become_targets(self):
        def hostile_links(*args, **kwargs):
            result = fixture_identity(*args, **kwargs)
            result["qualification_links"] = [{"url": "https://other.example/contact/"}, {"url": "http://127.0.0.1/"}, {"url": "javascript:alert(1)"}]
            return result
        with patch("wp_public_triage.business.extract_business", side_effect=hostile_links):
            self.run_fixture(self.batch(), pages={URL: pages_for(URL)[URL]})
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM tasks")["n"], 1)

    def test_business_reextract_keeps_versions_and_never_creates_agency_claims(self):
        batch = self.batch()
        self.run_fixture(batch)
        source_dates = self.store.rows("SELECT id,observed_at FROM observations ORDER BY id")
        totals = self.store.api_totals()
        original_count = self.store.one("SELECT COUNT(*) AS n FROM business_assessments")["n"]
        self.assertEqual(reextract_business(self.store, batch)["observations_reanalyzed"], 0)
        with patch("wp_public_triage.business.IDENTITY_VERSION", "business-next"):
            result = reextract_business(self.store, batch)
            repeated = reextract_business(self.store, batch)
        self.assertEqual(result, {"observations_reanalyzed": 3, "identity_version": "business-next", "network_calls": 0})
        self.assertEqual(repeated["observations_reanalyzed"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_assessments")["n"], original_count + 3)
        self.assertEqual(self.store.rows("SELECT id,observed_at FROM observations ORDER BY id"), source_dates)
        self.assertEqual(self.store.api_totals(), totals)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM claims")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM relations")["n"], 0)

    def test_business_reextract_expired_raw_keeps_prior_assessment_and_records_unknown(self):
        batch = self.batch()
        self.run_fixture(batch)
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00'")
        with patch("wp_public_triage.business.IDENTITY_VERSION", "business-next"):
            result = reextract_business(self.store, batch)
            targets = business_report(self.store, batch)["targets"]
        self.assertEqual(result["observations_reanalyzed"], 3)
        target = targets[0]
        self.assertFalse(target["qualified"])
        self.assertEqual(target["activity_state"], "unknown")
        self.assertEqual(target["location_state"], "unknown")
        versions = {row["analyzer_version"] for row in target["assessments"]}
        self.assertEqual(versions, {IDENTITY_VERSION, "business-next"})
        first = next(row for row in target["assessments"] if row["analyzer_version"] == IDENTITY_VERSION)
        self.assertEqual(first["result"]["activity_state"], "observed")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM claims")["n"], 0)

    def test_real_directory_host_patterns_remain_source_data_not_business_targets(self):
        for host in ("nosavis.com", "www.nosavis.com", "mairie.com", "www.mairie.com", "telephone.city"):
            with self.subTest(host=host):
                self.assertEqual(business_selection({"url": f"https://{host}/guide/plombier/lyon", "title": "Plombier Lyon"}), "directory_candidate")

    def test_bilik_and_indeed_are_publishers_not_plumbing_businesses(self):
        for host in ("bilik.fr", "www.bilik.fr"):
            self.assertEqual(business_selection({"url": "https://" + host + "/grenoble/plombier", "title": "Plombier à Grenoble • Artisans de confiance"}), "directory_candidate")
        for host in ("indeed.com", "fr.indeed.com", "indeed.fr"):
            self.assertEqual(business_selection({"url": "https://" + host + "/q-plombier-l-grenoble-emplois.html", "title": "Plombier Grenoble"}), "job_candidate")
        for url in ("https://bilik-plomberie.example/", "https://indeed-plomberie.example/", "https://bilik.fr.plomberie.example/"):
            self.assertEqual(business_selection({"url": url, "title": "Artisan plombier à Grenoble"}), "business_candidate")

    def test_observed_directory_platform_and_editorial_publishers_use_host_boundaries(self):
        publishers = {
            "directory_candidate": ("mappy.com", "petitfute.com", "petitfute.es", "assoce.fr", "cerfapp.fr",
                                    "annuaire-entreprises.data.gouv.fr", "net1901.org", "justacote.com",
                                    "menuisier.info", "houzz.com", "vidasso.fr"),
            "platform_candidate": ("helloasso.com",),
            "editorial_candidate": ("wikipedia.org", "ledauphine.com", "fest.fr", "leticketlyonnais.fr", "jds.fr"),
        }
        for selection, domains in publishers.items():
            for domain in domains:
                for host in (domain, "www." + domain, "fr." + domain):
                    with self.subTest(host=host):
                        self.assertEqual(business_selection({"url": "https://" + host + "/fiche/atelier-exemple",
                                                             "title": "Atelier Exemple"}), selection)
                for host in (domain + ".atelier.example", "atelier-" + domain):
                    with self.subTest(neighbour=host):
                        self.assertEqual(business_selection({"url": "https://" + host + "/", "title": "Atelier Exemple"}),
                                         "business_candidate")

    def test_mixed_portal_exclusions_require_the_observed_host_and_directory_route(self):
        for host, route in (("annecy-ville.fr", "/pro/"), ("acteurs-du-nord-isere.fr", "/services/")):
            for publisher in (host, "www." + host, "local." + host):
                for path in (route.rstrip("/"), route, route + "atelier-exemple?source=listing#fiche"):
                    with self.subTest(host=publisher, path=path):
                        self.assertEqual(business_selection({"url": "https://" + publisher + path,
                                                             "title": "Atelier Exemple"}), "directory_candidate")
            for url in ("https://" + host + "/", "https://" + host + route.rstrip("/") + "-creation/",
                        "https://" + host + ".atelier.example" + route + "atelier/",
                        "https://atelier.example" + route + "atelier/"):
                with self.subTest(url=url):
                    self.assertEqual(business_selection({"url": url, "title": "Atelier Exemple"}), "business_candidate")
        for url in ("https://www.potaunoir.com/programmation/compagnies-associees",
                    "https://reseaujeunesse73.fr/?DepartementDeLaSavoieDdacServiceCultur"):
            self.assertEqual(business_selection({"url": url, "title": "Structure Exemple"}), "business_candidate")

    def test_pet_and_tourism_results_are_classified_only_on_observed_catalogue_routes(self):
        routes = (("animaute.fr", "/gardiens-animaux-ville-exemple-80000", "platform_candidate"),
                  ("mykookie.pet", "/hotel-pension/chien", "platform_candidate"),
                  ("cozycozy.com", "/fr/camping-ville-exemple", "platform_candidate"),
                  ("campingfrance.com", "/recherchez-votre-camping/region/ville/etablissement", "directory_candidate"),
                  ("quimper-tourisme.bzh", "/en/camping/etablissement", "directory_candidate"),
                  ("quimper-tourisme.bzh", "/camping/page/2/", "directory_candidate"))
        for domain, path, selection in routes:
            for host in (domain, "www." + domain, "local." + domain):
                with self.subTest(host=host, path=path):
                    self.assertEqual(business_selection({"url": "https://" + host + path + "?lang=fr#fiche",
                                                         "title": "Établissement Exemple"}), selection)
            for host in (domain + ".etablissement.example", "etablissement-" + domain):
                self.assertEqual(business_selection({"url": "https://" + host + path, "title": "Établissement Exemple"}),
                                 "business_candidate")

    def test_catalogue_rules_keep_publisher_roots_other_routes_and_unproved_networks(self):
        for host in ("animaute.fr", "mykookie.pet", "cozycozy.com", "campingfrance.com", "quimper-tourisme.bzh"):
            for path in ("/", "/contact/", "/en/contact/", "/notre-etablissement/"):
                with self.subTest(host=host, path=path):
                    self.assertEqual(business_selection({"url": "https://" + host + path,
                                                         "title": "Notre établissement"}), "business_candidate")
        for url in ("https://etablissement.example/camping/", "https://etablissement.example/hotel-pension/chien",
                    "https://mykookie.pet/hotel-pensionnaire/", "https://quimper-tourisme.bzh/camping-car/",
                    "https://campingfrance.com/recherchez-votre-camping-car/",
                    "https://camping-exemple.brittanyhotels.net/fr/",
                    "https://www.sunelia.com/fr/france/region/camping/animation/"):
            self.assertEqual(business_selection({"url": url, "title": "Camping Exemple"}), "business_candidate")

    def test_morbihan_tourism_profiles_require_the_observed_exact_hosts_and_route(self):
        for domain in ("golfedumorbihan.es", "golfedumorbihan.nl"):
            for host in (domain, "www." + domain):
                for path in ("/fiche", "/fiche/", "/fiche/camping-exemple/?lang=fr#contact"):
                    with self.subTest(host=host, path=path):
                        self.assertEqual(business_selection({"url": "https://" + host + path,
                                                             "title": "Camping Exemple"}), "directory_candidate")
                for path in ("/", "/contact/", "/bereid-voor/praktische-informatie/contact/",
                             "/notre-camping/", "/fiches/camping-exemple/", "/fiche-camping/"):
                    with self.subTest(host=host, path=path):
                        self.assertEqual(business_selection({"url": "https://" + host + path,
                                                             "title": "Camping Exemple"}), "business_candidate")
            for host in ("camping." + domain, domain + ".camping.example", "camping-" + domain):
                with self.subTest(neighbour=host):
                    self.assertEqual(business_selection({"url": "https://" + host + "/fiche/camping-exemple/",
                                                         "title": "Camping Exemple"}), "business_candidate")
        for host in ("golfedumorbihan.fr", "golfedumorbihan.com", "golfedumorbihan.it", "camping.example"):
            self.assertEqual(business_selection({"url": "https://" + host + "/fiche/camping-exemple/",
                                                 "title": "Camping Exemple"}), "business_candidate")

    def test_h_wave_intermediaries_require_the_observed_exact_publisher_and_namespace(self):
        routes = (("airbnb.fr", "/rooms/12345", "platform_candidate"),
                  ("mapquest.com", "/fr/hauts-de-france/atelier-exemple-12345", "directory_candidate"),
                  ("mapquest.com", "/fr/nord/atelier-exemple-12345", "directory_candidate"),
                  ("mapquest.com", "/fr/pays-de-la-loire/atelier-exemple-12345", "directory_candidate"),
                  ("annuaire.lavoixdunord.fr", "/annuaire/ville/ville-exemple/atelier", "directory_candidate"),
                  ("lesentreprisesdupaysage.fr", "/localiser-un-paysagiste/region/ville-exemple/", "directory_candidate"),
                  ("toocamp.com", "/france/camping-ville-exemple-v123.html", "directory_candidate"),
                  ("ille-et-vilaine-tourisme.bzh", "/sejourner/hebergements/campings-saint-malo/", "directory_candidate"),
                  ("tourismebretagne.com", "/preparer-mon-sejour/ou-dormir/tous-les-hebergements/etablissement-exemple/", "directory_candidate"))
        for domain, path, selection in routes:
            for host in (domain, "www." + domain):
                for cms in ({"name": "WordPress", "state": "detected"}, {"name": None, "state": "unknown"}):
                    with self.subTest(host=host, path=path, cms=cms):
                        self.assertEqual(business_selection({"url": "https://" + host + path + "?lang=fr#contact",
                                                             "title": "Établissement Exemple", "cms": cms}), selection)
            for host in ("local." + domain, domain + ".etablissement.example", "etablissement-" + domain):
                with self.subTest(neighbour=host):
                    self.assertEqual(business_selection({"url": "https://" + host + path,
                                                         "title": "Établissement Exemple"}), "business_candidate")

    def test_h_wave_rules_keep_roots_other_routes_and_same_paths_on_client_sites(self):
        domains = ("airbnb.fr", "mapquest.com", "annuaire.lavoixdunord.fr", "lesentreprisesdupaysage.fr",
                   "toocamp.com", "ille-et-vilaine-tourisme.bzh", "tourismebretagne.com")
        for domain in domains:
            for path in ("/", "/contact/", "/notre-etablissement/"):
                with self.subTest(domain=domain, path=path):
                    self.assertEqual(business_selection({"url": "https://" + domain + path,
                                                         "title": "Établissement Exemple"}), "business_candidate")
        neighbours = ("https://airbnb.fr/rooms-exemple/", "https://airbnb.com/rooms/12345",
                      "https://mapquest.com/fr/region-non-observee/atelier-exemple-12345",
                      "https://mapquest.com/fr/nord-est/atelier-exemple-12345",
                      "https://lavoixdunord.fr/annuaire/ville/atelier/",
                      "https://annuaire.lavoixdunord.fr/annuaire-exemple/",
                      "https://lesentreprisesdupaysage.fr/localiser-un-paysagiste-exemple/",
                      "https://toocamp.com/france/camping-ville-exemple-a123.html",
                      "https://toocamp.com/espagne/camping-ville-exemple-v123.html",
                      "https://ille-et-vilaine-tourisme.bzh/sejourner/hebergements/campings-autre-ville/",
                      "https://tourismebretagne.com/preparer-mon-sejour/ou-dormir/notre-etablissement/",
                      "https://etablissement.example/rooms/12345",
                      "https://etablissement.example/fr/nord/atelier-exemple-12345",
                      "https://etablissement.example/localiser-un-paysagiste/region/ville/",
                      "https://etablissement.example/france/camping-ville-exemple-v123.html")
        for url in neighbours:
            with self.subTest(url=url):
                self.assertEqual(business_selection({"url": url, "title": "Établissement Exemple"}), "business_candidate")

    def test_h_intermediaries_remain_exact_discoveries_without_being_visited(self):
        intermediaries = ("https://www.airbnb.fr/rooms/12345?source=search",
                          "https://www.mapquest.com/fr/nord/atelier-exemple-12345",
                          "https://annuaire.lavoixdunord.fr/annuaire/ville/ville-exemple/atelier",
                          "https://www.lesentreprisesdupaysage.fr/localiser-un-paysagiste/region/ville/",
                          "https://www.toocamp.com/france/camping-ville-exemple-v123.html",
                          "https://www.ille-et-vilaine-tourisme.bzh/sejourner/hebergements/campings-saint-malo/",
                          "https://www.tourismebretagne.com/preparer-mon-sejour/ou-dormir/tous-les-hebergements/etablissement/")
        items = [{"url": url, "title": "Établissement Exemple", "rank": rank}
                 for rank, url in enumerate((*intermediaries, URL), 1)]
        batch = self.batch(max_business_pages=1)
        collector = FakeCollector({URL: pages_for(URL)[URL]})
        run_business(self.store, batch, BusinessClient(items), collector=collector, progress=lambda _: None)
        discoveries = self.store.rows("SELECT url,data_json FROM discoveries WHERE batch_id=? ORDER BY id", (batch,))
        self.assertEqual([row["url"] for row in discoveries], [item["url"] for item in items])
        self.assertEqual([json.loads(row["data_json"]) for row in discoveries], items)
        self.assertEqual(collector.calls, [URL])
        self.assertEqual([target["site"] for target in business_report(self.store, batch)["targets"]], [URL.rstrip("/")])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 0)

    def test_h_intermediary_reassessment_preserves_human_choices_and_dated_cms(self):
        from wp_public_triage.business_review import review_business
        urls = ("https://www.airbnb.fr/rooms/12345",
                "https://annuaire.lavoixdunord.fr/annuaire/ville/ville-exemple/atelier",
                "https://www.lesentreprisesdupaysage.fr/localiser-un-paysagiste/region/ville/", URL)
        items = [{"url": url, "title": "Établissement Exemple"} for url in urls]
        pages = {url: html_page(url, '<meta name="generator" content="WordPress 6.9">'
                                    '<h1>Établissement Exemple</h1><address>12 rue Exemple, Lyon</address>',
                                fetched_at=now()) for url in urls}
        batch = self.batch(max_business_pages=1)
        with patch("wp_public_triage.business.business_selection", return_value="business_candidate"):
            self.run_fixture(batch, pages=pages, client=BusinessClient(items))
        prior = business_report(self.store, batch)
        targets = {target["site"]: target for target in prior["targets"] + prior["excluded_targets"]}
        accepted = review_business(self.store, targets["https://www.airbnb.fr"]["target_id"], "accepted", "Choix historique conservé")
        rejected = review_business(self.store, targets["https://annuaire.lavoixdunord.fr"]["target_id"], "rejected", "Fiche de tiers refusée")
        tables = ("batches", "sites", "organizations", "discoveries", "tasks", "task_edges", "observations",
                  "business_assessments", "business_reviews", "technical_analyses", "api_calls", "http_calls", "relations", "claims")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in tables}
        changes = self.store.db.total_changes
        report = business_report(self.store, batch)
        retained = next(target for target in report["targets"] if target["target_id"] == accepted["target_id"])
        refused = next(target for target in report["excluded_targets"] if target["target_id"] == rejected["target_id"])
        self.assertEqual(report["selector_version"], "business-selection-7")
        self.assertEqual((retained["selection_basis"], retained["review"]["decision"]), ("human_accepted", "accepted"))
        self.assertEqual(refused["review"]["decision"], "rejected")
        self.assertFalse(retained["automatic_eligible"])
        self.assertFalse(retained["qualified"])
        self.assertFalse(refused["automatic_eligible"])
        self.assertEqual(retained["activity_state"], "observed")
        self.assertEqual(retained["discoveries"][0]["automatic_selection"], "platform_candidate")
        self.assertEqual(refused["discoveries"][0]["automatic_selection"], "directory_candidate")
        self.assertTrue(all(json.loads(row["result_json"])["cms"]["state"] == "detected"
                            for row in before["technical_analyses"]))
        self.assertEqual(self.store.db.total_changes, changes)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)

    def test_tourism_profiles_stay_discoveries_without_becoming_client_sites(self):
        profiles = ("https://www.golfedumorbihan.es/fiche/camping-exemple-es/",
                    "https://www.golfedumorbihan.nl/fiche/camping-exemple-nl/")
        batch = self.batch(city="Vannes", activity="camping", max_business_pages=1)
        collector = FakeCollector({URL: html_page(URL, '<h1>Camping Exemple</h1>', fetched_at=now())})
        identity = fixture_identity(URL, "", city="Vannes", activity="camping")
        identity["qualification_links"] = []
        with patch("wp_public_triage.business.extract_business", return_value=identity):
            run_business(self.store, batch, BusinessClient([{"url": url, "title": "Camping Exemple"}
                                                          for url in (*profiles, URL)]),
                         collector=collector, progress=lambda _: None)
        self.assertEqual(len(self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (batch,))), 3)
        self.assertEqual(collector.calls, [URL])
        self.assertEqual([row["site"] for row in business_report(self.store, batch)["targets"]], [URL.rstrip("/")])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 0)

    def test_tourism_profile_reassessment_preserves_publisher_activity_cms_and_human_reviews(self):
        from wp_public_triage.business_review import review_business
        profiles = ("https://www.golfedumorbihan.es/fiche/camping-exemple-es/",
                    "https://www.golfedumorbihan.nl/fiche/camping-exemple-nl/")
        urls = (*profiles, URL)
        pages = {url: html_page(url, '<meta name="generator" content="WordPress 6.9">'
                                    '<h1>Camping Exemple</h1><address>12 rue Exemple, 56000 Vannes</address>',
                                fetched_at=now()) for url in urls}

        def publisher_identity(url, html, *, city, activity):
            identity = fixture_identity(url, html, city=city, activity=activity)
            identity.update(name="Éditeur touristique" if url in profiles else "Camping Exemple",
                            identity_evidence=[{"kind": "schema_publisher_name", "source_url": url,
                                                "locator": "schema/publisher", "excerpt": "Éditeur touristique"}],
                            activity_evidence=[{"kind": "service_offer_claim", "source_url": url,
                                                "locator": "h1", "excerpt": "Camping Exemple"}],
                            address_evidence=[{"kind": "html_publisher_address", "source_url": url,
                                               "locator": "footer/address", "excerpt": "12 rue Exemple, 56000 Vannes"}],
                            qualification_links=[])
            return identity

        batch = self.batch(city="Vannes", activity="camping", max_business_pages=1)
        with patch("wp_public_triage.business.business_selection", return_value="business_candidate"), \
                patch("wp_public_triage.business.extract_business", side_effect=publisher_identity):
            self.run_fixture(batch, pages=pages,
                             client=BusinessClient([{"url": url, "title": "Camping Exemple"} for url in urls]))
        original = business_report(self.store, batch)
        self.assertEqual((len(original["targets"]), len(original["excluded_targets"])), (1, 2))
        old = {target["site"]: target for target in original["excluded_targets"]}
        es, nl = (old["https://www.golfedumorbihan." + suffix] for suffix in ("es", "nl"))
        accepted = review_business(self.store, es["target_id"], "accepted", "Contexte historique conservé")
        rejected = review_business(self.store, nl["target_id"], "rejected", "Fiche de tiers refusée")
        tables = ("sites", "organizations", "discoveries", "tasks", "observations", "business_assessments",
                  "business_reviews", "technical_analyses", "api_calls", "relations", "claims", "aliases")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in tables}
        changes = self.store.db.total_changes
        report = business_report(self.store, batch)
        retained = next(target for target in report["targets"] if target["target_id"] == accepted["target_id"])
        refused = next(target for target in report["excluded_targets"] if target["target_id"] == rejected["target_id"])
        self.assertEqual(report["selector_version"], "business-selection-7")
        self.assertEqual((retained["selection_basis"], retained["review"]["decision"]), ("human_accepted", "accepted"))
        self.assertEqual(refused["review"]["decision"], "rejected")
        for target in (retained, refused):
            self.assertFalse(target["automatic_eligible"])
            self.assertFalse(target["qualified"])
            self.assertEqual(target["name_observed"], "Éditeur touristique")
            self.assertEqual(target["activity_state"], "observed")
            self.assertEqual(target["activity_evidence"][0]["excerpt"], "Camping Exemple")
            self.assertEqual(target["discoveries"][0]["automatic_selection"], "directory_candidate")
            self.assertEqual(target["automatic_exclusion_codes"], ["excluded_directory"])
        self.assertTrue(all(json.loads(row["result_json"])["cms"]["state"] == "detected"
                            for row in before["technical_analyses"]))
        self.assertEqual(self.store.db.total_changes, changes)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM aliases")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 0)

    def test_catalogue_reassessment_keeps_human_choices_cms_and_sources_separate(self):
        from wp_public_triage.business_review import business_site_anchors, review_business
        urls = ("https://www.animaute.fr/gardiens-animaux-ville-exemple-80000",
                "https://mykookie.pet/hotel-pension/chien",
                "https://www.campingfrance.com/recherchez-votre-camping/region/ville/etablissement",
                "https://www.quimper-tourisme.bzh/en/camping/etablissement", URL)
        pages = {url: html_page(url, '<meta name="generator" content="WordPress 6.9"><h1>Établissement Exemple</h1>',
                                fetched_at=now()) for url in urls}
        batch = self.batch(max_business_pages=1)
        with patch("wp_public_triage.business.business_selection", return_value="business_candidate"):
            self.run_fixture(batch, pages=pages, client=BusinessClient([{"url": url, "title": "Établissement Exemple"} for url in urls]))
        targets = {row["site"]: row for row in business_report(self.store, batch)["targets"] +
                   business_report(self.store, batch)["excluded_targets"]}
        review_business(self.store, targets["https://mykookie.pet"]["target_id"], "accepted", "Revue historique à conserver")
        review_business(self.store, targets["https://www.campingfrance.com"]["target_id"], "rejected", "Écart humain à conserver")
        review_business(self.store, targets["https://www.animaute.fr"]["target_id"], "ambiguous", "Contexte laissé ambigu")
        tables = ("batches", "discoveries", "observations", "technical_analyses", "business_assessments", "business_reviews")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in tables}
        changes = self.store.db.total_changes
        report = business_report(self.store, batch)
        self.assertEqual((report["summary"]["candidate_business_sites"], report["summary"]["excluded_business_sites"]), (2, 3))
        kept = next(row for row in report["targets"] if row["site"] == "https://mykookie.pet")
        self.assertEqual((kept["review"]["decision"], kept["selection_basis"], kept["automatic_eligible"]),
                         ("accepted", "human_accepted", False))
        self.assertFalse(kept["qualified"])
        self.assertEqual(kept["discoveries"][0]["automatic_selection"], "platform_candidate")
        anchors = business_site_anchors(self.store, {**report, "targets": report["targets"] + report["excluded_targets"]})
        by_site = {row["site"]: row["business"] for row in anchors}
        self.assertEqual(by_site["https://www.campingfrance.com"]["review"]["decision"], "rejected")
        self.assertEqual(by_site["https://www.animaute.fr"]["review"]["decision"], "ambiguous")
        self.assertTrue(all(json.loads(row["result_json"])["cms"]["state"] == "detected" for row in before["technical_analyses"]))
        self.assertEqual(self.store.db.total_changes, changes)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)

    def test_current_selector_read_view_preserves_old_reviews_identity_and_cms_evidence(self):
        from wp_public_triage.business_review import business_site_anchors, review_business
        urls = ("https://assoce.fr/fiche/atelier-exemple", "https://www.helloasso.com/associations/atelier-exemple",
                "https://www.ledauphine.com/culture-loisirs/2025/01/01/atelier-exemple",
                "https://fr.indeed.com/q-atelier-exemple-emplois.html", URL)
        items = [{"url": url, "title": "Atelier Exemple"} for url in urls]
        pages = {url: html_page(url, '<h1>Atelier Exemple</h1><link rel="stylesheet" href="/wp-content/themes/exemple/style.css">'
                                     '<script src="/wp-includes/js/exemple.js"></script>',
                                fetched_at=now()) for url in urls}
        batch = self.batch(max_business_pages=1)
        with patch("wp_public_triage.business.business_selection", return_value="business_candidate"):
            self.run_fixture(batch, pages=pages, client=BusinessClient(items))
        old_targets = {row["site"]: row for row in business_report(self.store, batch)["targets"] +
                       business_report(self.store, batch)["excluded_targets"]}
        accepted = review_business(self.store, old_targets["https://www.helloasso.com"]["target_id"], "accepted", "Choix humain historique")
        rejected = review_business(self.store, old_targets[URL.rstrip("/")]["target_id"], "rejected", "Exclusion humaine historique")
        tables = ("batches", "discoveries", "tasks", "observations", "business_assessments", "business_reviews", "technical_analyses", "api_calls")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in tables}
        changes = self.store.db.total_changes

        report = business_report(self.store, batch)
        self.assertEqual(report["selector_version"], "business-selection-7")
        self.assertEqual(report["summary"]["candidate_business_sites"], 2)
        self.assertEqual(report["summary"]["automatic_business_sites"], 1)
        self.assertEqual(report["summary"]["human_retained_business_sites"], 1)
        self.assertEqual(report["summary"]["excluded_business_sites"], 3)
        self.assertEqual({code for target in report["excluded_targets"] for code in target["exclusion_codes"]},
                         {"excluded_directory", "excluded_editorial", "excluded_job_board"})
        retained = next(target for target in report["targets"] if target["target_id"] == accepted["target_id"])
        self.assertTrue(retained["eligible"])
        self.assertFalse(retained["automatic_eligible"])
        self.assertTrue(retained["human_selection_override"])
        self.assertEqual(retained["selection_basis"], "human_accepted")
        self.assertEqual(retained["selection_state"], "human_accepted")
        self.assertEqual(retained["automatic_exclusion_codes"], ["excluded_platform"])
        self.assertEqual(retained["discoveries"][0]["automatic_selection"], "platform_candidate")
        self.assertFalse(retained["qualified"])
        self.assertFalse(retained["qualification"]["qualified"])
        summary = self.store.summary(batch)
        self.assertEqual(summary["qualified_businesses"], 1)
        self.assertEqual(summary["acceptance"]["qualified_businesses"], 1)
        self.assertEqual(summary["acceptance"]["reviewed_sites"], 0)
        self.assertFalse(summary["acceptance"]["met"])
        self.assertTrue(all(discovery["automatic_selector_version"] == "business-selection-7"
                            for target in report["targets"] + report["excluded_targets"] for discovery in target["discoveries"]))
        anchors = business_site_anchors(self.store, {**report, "targets": report["targets"] + report["excluded_targets"]})
        preserved_reviews = {anchor["business"]["review"]["id"]: anchor["business"]["review"]
                             for anchor in anchors if anchor["business"]["review"]}
        self.assertEqual(preserved_reviews[accepted["id"]]["decision"], "accepted")
        self.assertEqual(preserved_reviews[rejected["id"]]["decision"], "rejected")
        from wp_public_triage.dashboard import site_detail, snapshot
        for scope in (batch, "all"):
            view = snapshot(self.store, scope)
            kept = next(site for site in view["sites"] if site["site_id"] == retained["site_id"])
            self.assertEqual(kept["human_decision"], "accepted")
            self.assertEqual(kept["business"]["selection_basis"], "human_accepted")
            self.assertFalse(kept["business"]["automatic_eligible"])
            self.assertEqual(kept["cms"]["state"], "detected")
            self.assertEqual(site_detail(self.store, scope, retained["site_id"])["business"]["review"]["decision"], "accepted")
            refused = next(site for site in view["sites"] if site["site_id"] == old_targets[URL.rstrip("/")]["site_id"])
            self.assertEqual(refused["human_decision"], "rejected")
        self.assertTrue(all(json.loads(row["result_json"])["cms"]["state"] == "detected"
                            for row in before["technical_analyses"]))
        self.assertEqual(self.store.db.total_changes, changes)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)
        review_business(self.store, accepted["target_id"], "rejected", "Choix humain ultérieur conservé")
        revised = business_report(self.store, batch)
        refused_platform = next(target for target in revised["excluded_targets"] if target["target_id"] == accepted["target_id"])
        self.assertEqual(refused_platform["review"]["decision"], "rejected")
        self.assertFalse(refused_platform["eligible"])
        self.assertFalse(refused_platform["automatic_eligible"])
        self.assertFalse(refused_platform["human_selection_override"])
        self.assertEqual(refused_platform["discoveries"][0]["automatic_selection"], "platform_candidate")

    def test_selector_reassessment_cancels_only_unobserved_intermediary_tasks_and_preserves_reviews(self):
        from wp_public_triage.business_review import review_business
        bilik = "https://www.bilik.fr/grenoble/plombier"
        indeed = "https://fr.indeed.com/q-plombier-l-grenoble-emplois.html"
        items = [{"url": url, "title": "Plombier Grenoble"} for url in (bilik, indeed, URL)]
        pages = {url: html_page(url, '<h1>Plombier Grenoble</h1>', fetched_at=now()) for url in (bilik, indeed, URL)}
        batch = self.batch(max_business_pages=1)
        with patch("wp_public_triage.business.business_selection", return_value="business_candidate"):
            self.run_fixture(batch, pages=pages, client=BusinessClient(items))
        target = self.store.one("SELECT b.id,b.organization_id FROM business_targets b JOIN sites s ON s.id=b.site_id WHERE s.identity_key='https://www.bilik.fr'")
        review_business(self.store, target["id"], "rejected", "Décision historique synthétique conservée")
        with self.store.transaction():
            pending = self.store.enqueue(batch, target["organization_id"], "https://www.bilik.fr/contact", "business_identity")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in ("discoveries", "observations", "business_assessments", "business_reviews", "relations", "claims")}
        totals = self.store.api_totals()
        self.assertEqual(reextract_business(self.store, batch)["network_calls"], 0)
        report = business_report(self.store, batch)
        self.assertEqual(report["summary"]["candidate_business_sites"], 1)
        self.assertEqual(report["summary"]["excluded_business_sites"], 2)
        self.assertEqual({code for item in report["excluded_targets"] for code in item["exclusion_codes"]}, {"excluded_directory", "excluded_job_board"})
        self.assertTrue(all(not item["qualified"] and not item["qualification"]["qualified"] for item in report["excluded_targets"]))
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE id=?", (pending,))["state"], "skipped")
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)
        self.assertEqual(self.store.api_totals(), totals)

    def test_new_selection_excludes_old_target_without_deleting_sources_or_assessments(self):
        import wp_public_triage.business as business
        old_url = "https://nosavis.com/plombier/rhone/lyon/"
        client = BusinessClient([{"url": old_url, "title": "Plombier à Lyon"}, {"url": URL, "title": "Artisan direct"}])
        pages = {old_url: html_page(old_url, '<h1>Plombier Lyon</h1>', fetched_at=now()), URL: pages_for(URL)[URL]}
        batch = self.batch(max_business_pages=1)
        with patch("wp_public_triage.business._DIRECTORIES", business._DIRECTORIES - {"nosavis.com"}):
            self.run_fixture(batch, pages=pages, client=client)
        before = {table: self.store.one("SELECT COUNT(*) AS n FROM " + table)["n"] for table in ("business_targets", "business_assessments", "observations", "discoveries", "task_edges", "organizations")}
        report = business_report(self.store, batch)
        self.assertEqual(report["summary"]["candidate_business_sites"], 1)
        self.assertEqual(report["summary"]["excluded_business_sites"], 1)
        self.assertEqual(report["summary"]["historical_business_sites"], 2)
        self.assertEqual(report["targets"][0]["site"], URL.rstrip("/"))
        excluded = report["excluded_targets"][0]
        self.assertEqual(excluded["site"], "https://nosavis.com")
        self.assertFalse(excluded["eligible"])
        self.assertEqual(excluded["selection_state"], "excluded")
        self.assertIn("directory_candidate", excluded["exclusion_reason"])
        self.assertEqual(excluded["selector_version"], "business-selection-7")
        self.assertEqual(len(excluded["assessments"]), 1)
        self.assertEqual(excluded["discoveries"][0]["data"]["url"], old_url)
        with self.store.transaction():
            pending = self.store.enqueue(batch, excluded["organization_id"], "https://nosavis.com/contact/", "business_identity")
        totals = self.store.api_totals()
        reextract_business(self.store, batch)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE id=?", (pending,))["state"], "skipped")
        self.assertEqual(self.store.api_totals(), totals)
        self.assertEqual({table: self.store.one("SELECT COUNT(*) AS n FROM " + table)["n"] for table in before if table != "task_edges"}, {table: count for table, count in before.items() if table != "task_edges"})
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM claims")["n"], 0)

    def test_other_address_and_intermediary_limits_are_preserved_without_forcing_locality(self):
        def intermediary(*args, **kwargs):
            result = fixture_identity(*args, **kwargs)
            result.update(activity_state="ambiguous", location_state="service_area_only", address_evidence=[],
                          other_address_evidence=[{"kind": "address", "source_url": args[0], "locator": "address", "excerpt": "Siège à Paris"}],
                          limitations=["Intermédiaire déclaré, ne réalise pas lui-même les prestations"])
            return result
        with patch("wp_public_triage.business.extract_business", side_effect=intermediary):
            result = self.run_fixture(self.batch())
        target = result["business"]["targets"][0]
        self.assertFalse(target["qualified"])
        self.assertEqual(target["qualification"]["activity_state"], "ambiguous")
        self.assertEqual(target["qualification"]["location_state"], "service_area_only")
        self.assertEqual(len(target["qualification"]["other_address_evidence"]), 3)
        self.assertEqual(target["qualification"]["other_address_evidence"][0]["excerpt"], "Siège à Paris")
        self.assertEqual(target["qualification"]["limitations"], ["Intermédiaire déclaré, ne réalise pas lui-même les prestations"])


if __name__ == "__main__":
    unittest.main()
