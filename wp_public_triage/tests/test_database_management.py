"""Database campaigns join the ordinary corpus, quotas, exports and path phase."""
import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

from wp_public_triage.analysis_export import build_analysis_archive
from wp_public_triage.anomaly_campaign import wordpress_anomaly_report
from wp_public_triage.business import _business_batch, business_report, run_business
from wp_public_triage.corpus_expansion import _child, create_plan, report, submit_plan_searches
from wp_public_triage.dataforseo import database_search_cost
from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.database_discovery import database_discovery_configuration, database_query_key, discover_database
from wp_public_triage.management import create_campaign, get_job, list_campaigns
from wp_public_triage.management_worker import _dispatch, _new_campaign
from wp_public_triage.pipeline import submit_standard_queries
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import Store, now
from wp_public_triage.tests import test_management_http as http_baseline
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


class DatabaseClient:
    timeout = 30

    def __init__(self, urls):
        self.urls = urls
        self.accounts = self.purchases = 0

    def account(self):
        self.accounts += 1
        return {"cost_usd": "0", "balance_usd": "1"}

    def result(self, source, selector, limit, country):
        self.purchases += 1
        assert country == "FR"
        return {"state": "done", "cost_usd": str(database_search_cost(source, limit)),
                "request_id": "fixture-database-task", "items": [
                    {"url": url, "title": "Entreprise fixture", "description": "",
                     "type": "organic", "resolution_state": "direct_url",
                     "provider_evidence": {"technology": selector, "observed_at": "2026-01-01"}}
                    for url in self.urls]}

    def business_listings(self, category, *, limit, country):
        return self.result("business_listings", category, limit, country)

    def domains_by_technology(self, technology, *, limit, country):
        return self.result("technology", technology, limit, country)


class DatabaseManagementTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        guard = patch("socket.create_connection", side_effect=AssertionError("No live network"))
        guard.start(); self.addCleanup(guard.stop)
        set_limits(self.store, {"max_pages_per_site": 20})

    def campaign(self, **changes):
        return create_campaign(self.store, {"name": "Base technologique fixture", "channel": "technology",
            "technology": "wordpress", "result_limit": 16, **changes})

    def batch(self, job):
        plan = report(self.store, _new_campaign(self.store, job))
        return plan, plan["steps"][0]["batch_id"]

    def test_exact_queued_scope_and_replay_preserve_caps_without_any_collection(self):
        job = self.campaign(idempotency_key="database-fixture", limits={"pages_per_site": 20, "max_gets": 31})
        self.assertEqual(self.campaign(idempotency_key="database-fixture", limits={"pages_per_site": 20, "max_gets": 31})["id"], job["id"])
        plan, batch = self.batch(job)
        config = _business_batch(self.store, batch)["config"]
        self.assertEqual((config["database_source"], config["database_technology"], config["database_limit"]), ("technology", "wordpress", 16))
        self.assertEqual(config["queries"], [])
        self.assertEqual(config["max_businesses"], 16)
        self.assertEqual(config["max_gets"], 31)
        self.assertEqual(config["managed_campaign_id"], plan["id"])
        self.assertEqual(self.store.api_totals()["calls"], 0)
        dto = list_campaigns(self.store)["campaigns"][0]
        self.assertEqual((dto["channel"], dto["technology"], dto["result_limit"]), ("technology", "wordpress", 16))

    def test_legacy_and_database_scopes_cannot_mix_or_accept_raw_filters(self):
        for changes in ({"cities": []}, {"profile": None}, {"activity": "traiteur"}, {"category": "campground"},
                        {"result_limit": 0}, {"result_limit": 101}, {"result_limit": True},
                        {"technology": "unknown"}, {"technology": []}, {"filters": []}, {"country": "US"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.campaign(**changes)
        with self.assertRaises(ValueError):
            create_campaign(self.store, {"name": "Ancien canal", "channel": "agency", "cities": ["Lyon"], "result_limit": 50})
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_durable_child_cannot_change_its_paid_database_scope(self):
        plan, batch = self.batch(self.campaign())
        config = self.store.batch(batch)["config"]
        config["database_limit"] = 17
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (json.dumps(config), batch))
        with self.assertRaises(ValueError):
            _child(self.store, plan, 0)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_database_has_no_standard_submission_and_legacy_adoption_ignores_it(self):
        job = create_campaign(self.store, {"name": "France entreprises", "channel": "business_listings", "category": "campground"})
        plan, batch = self.batch(job)
        with patch("wp_public_triage.corpus_expansion.submit_standard_queries", side_effect=AssertionError("Wrong API")):
            result = submit_plan_searches(self.store, plan["id"], client=object(), progress=lambda _: None)
        self.assertEqual(result["submitted"], 0)
        with self.assertRaises(ValueError):
            submit_standard_queries(self.store, batch, object())
        legacy = create_plan(self.store, [{"kind": "business", "city": "France", "activity": "camping"}])
        self.assertNotEqual(_child(self.store, report(self.store, legacy), 0), batch)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_sixteen_sites_are_collected_and_resume_never_rebuys_the_database(self):
        _, batch = self.batch(self.campaign())
        urls = [f"https://client-{index}.example/" for index in range(16)]
        pages = {url: html_page(url, '<meta name="generator" content="WordPress 6.6"><h1>Entreprise fixture</h1>', fetched_at=now()) for url in urls}
        client = DatabaseClient(urls)
        first = run_business(self.store, batch, client=client, collector=FakeCollector(pages), progress=lambda _: None, stop_after=1)
        self.assertEqual(first["batch"]["state"], "paused")
        totals = self.store.api_totals()
        final = run_business(self.store, batch, client=None, collector=FakeCollector(pages), progress=lambda _: None)
        self.assertEqual(final["batch"]["state"], "complete")
        self.assertEqual((client.accounts, client.purchases), (1, 1))
        self.assertEqual(self.store.api_totals(), totals)
        targets = business_report(self.store, batch)["targets"]
        self.assertEqual(len(targets), 16)
        self.assertTrue(all(item["location_state"] == "unknown" for item in targets))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 16)

    def test_provider_technology_alone_creates_no_local_wordpress_evidence(self):
        _, batch = self.batch(self.campaign(result_limit=1))
        url = "https://no-cms-proof.example/"
        run_business(self.store, batch, client=DatabaseClient([url]), collector=FakeCollector({url:html_page(url, "<h1>Entreprise</h1>", fetched_at=now())}), progress=lambda _: None)
        self.assertEqual(wordpress_anomaly_report(self.store)["eligible_wordpress_site_ids"], [])

    def test_canonical_contract_keeps_a_paid_legacy_result_and_its_original_query(self):
        canonical = database_discovery_configuration("technology", technology="wordpress", limit=5)
        legacy = {**canonical, "database_discovery_kind": "database-discovery-1"}
        self.assertNotEqual(database_query_key(canonical), database_query_key(legacy))
        old_query = json.dumps({"source":"technology", "country":"FR", "category":None, "technology":"wordpress", "limit":5}, ensure_ascii=False, sort_keys=True)
        self.assertEqual(database_query_key(legacy), old_query)
        batch = self.store.create_batch(legacy, source="business")
        call, _ = self.store.reserve_api(batch, "technology", old_query, "0.018")
        self.store.finish_api(call["id"], result={"state":"done", "cost_usd":"0.012", "items":[], "payload":{"returned_count":0}})
        before = self.store.api_totals()
        result = discover_database(self.store,batch,None,time.monotonic()+10,lambda _:None)
        self.assertEqual(result["items"], [])
        self.assertEqual(self.store.api_totals(), before)

    def test_unsubmitted_legacy_technology_cannot_be_charged_under_changed_payload(self):
        config = {**database_discovery_configuration("technology", technology="wordpress"), "database_discovery_kind":"database-discovery-1"}
        batch = self.store.create_batch(config, source="business")
        client = DatabaseClient([])
        with self.assertRaises(ProviderError):
            discover_database(self.store,batch,client,time.monotonic()+10,lambda _:None)
        self.assertEqual((client.accounts,client.purchases),(0,0))
        self.assertEqual(self.store.api_totals()["calls"],0)

    def test_managed_database_runs_into_scoped_public_path_phase_and_exports_provenance(self):
        job = self.campaign(result_limit=1, limits={"pages_per_site": 20})
        url = "https://managed-cms.example/"
        collector = FakeCollector({url:html_page(url, '<meta name="generator" content="WordPress 6.6"><h1>Entreprise fixture</h1>', fetched_at=now())})
        def execute(store, batch, **options):
            return run_business(store, batch, collector=collector, **options)
        with patch("wp_public_triage.corpus_expansion.run_business", side_effect=execute), \
             patch("wp_public_triage.research_runner.update_reports", side_effect=lambda store, **_:wordpress_anomaly_report(store)):
            result = _dispatch(self.store, job, lambda _:DatabaseClient([url]), lambda _: None)
        self.assertEqual(result["phase"], "checking_paths")
        self.assertEqual(result["path_sites"], 1)
        current = get_job(self.store, job["id"])
        self.assertEqual(current["path_effective_limits"]["pages_per_site"], 20)
        archive = build_analysis_archive(self.store, "a"*32, {"scope":"campaign", "campaign_id":current["campaign_id"], "include_html":False})
        path = self.store.path.parent / "exports" / "agent-bundles" / archive["filename"]
        with zipfile.ZipFile(path) as bundle:
            discoveries = [json.loads(line) for line in bundle.read("tables/discoveries.jsonl").decode().splitlines()]
            self.assertEqual(len(discoveries), 1)
            self.assertEqual(discoveries[0]["source"], "dataforseo_domains_by_technology")
            self.assertIn("provider_evidence", discoveries[0]["data"])
            calls = [json.loads(line) for line in bundle.read("tables/api_calls.jsonl").decode().splitlines()]
            self.assertTrue(all("result_json" not in call and "result" not in call for call in calls))


class DatabaseHTTPTests(unittest.TestCase):
    request = http_baseline.ManagementHTTPTests.request
    stop = http_baseline.ManagementHTTPTests.stop

    def setUp(self):
        http_baseline.ManagementHTTPTests.setUp(self)
        guard = patch("wp_public_triage.dataforseo._http_request", side_effect=AssertionError("No provider request"))
        guard.start(); self.addCleanup(guard.stop)

    def test_catalogue_and_priced_preview_are_authenticated_and_readonly(self):
        path = "/api/manage/database-discovery"
        self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(self.request(path, Host="foreign.example")[0], 403)
        with patch("wp_public_triage.provider_settings.provider_credentials", side_effect=AssertionError("No credential read")), \
             patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not mutate")):
            for query, cost in (("", None),("?source=technology&technology=wordpress&limit=50", "0.072"),
                                ("?source=business_listings&category=campground&limit=50", "0.030")):
                status, headers, raw = self.request(path+query)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                data = json.loads(raw)
                self.assertEqual({source["id"] for source in data["sources"]}, {"technology", "business_listings"})
                if cost:
                    from decimal import Decimal
                    self.assertEqual(Decimal(data["preview"]["nominal_cost_usd"]), Decimal(cost))
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)

    def test_invalid_queries_and_csrf_cannot_launch_collection(self):
        for query in ("source=technology&technology=wordpress&limit=0", "source=unknown", "source=technology&technology=wordpress&limit=101",
                      "source=technology&technology=wordpress&limit=1&limit=2", "source=technology&technology=wordpress&filters=x"):
            with self.subTest(query=query):
                self.assertEqual(self.request("/api/manage/database-discovery?"+query)[0], 400)
        payload = {"name":"WP nationaux", "channel":"technology", "technology":"wordpress", "result_limit":50, "idempotency_key":"http-database-fixture"}
        self.assertEqual(self.request("/api/manage/campaigns",payload,csrf=False)[0],403)
        first = self.request("/api/manage/campaigns",payload)
        second = self.request("/api/manage/campaigns",payload)
        self.assertEqual((first[0],second[0]),(202,202))
        self.assertEqual(json.loads(first[2])["result"]["id"],json.loads(second[2])["result"]["id"])
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"],0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"],0)


if __name__ == "__main__":
    unittest.main()
