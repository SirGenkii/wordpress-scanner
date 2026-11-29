"""Refresh fixtures exercise actual budgets and provenance without network I/O."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.pipeline import configuration, record_page, run_batch
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.refresh import REFRESH_LIMITS, create_refresh, refresh_report, run_refresh
from wp_public_triage.storage import Store, dumps, now, site_key
from wp_public_triage.tests.test_pipeline import AGENCY_A, AGENCY_B, CONTACT, SHOP, FakeCollector, fixtures, html_page


def additional_parent(store, url="https://second-client.example/", city="Paris", max_cost_usd="0.05"):
    """A distinct source context with a genuine synthetic reference and visit."""
    batch = store.create_batch({**configuration(city=city), "max_cost_usd": max_cost_usd}, source="import")
    agency_url = "https://agency-" + batch + ".example/"
    with store.transaction():
        agency = store.agency(agency_url, "Agence de fixture " + city)
        source_task = store.enqueue(batch, agency, agency_url, "agency")
    source = record_page(store, store.one("SELECT * FROM tasks WHERE id=?", (source_task,)),
                         html_page(agency_url, '<h1>Agence de fixture</h1>', fetched_at=now()))
    with store.transaction():
        store.claim(agency, source, {"url": url, "state": "candidate", "client_name": "Client de fixture", "context": "Référence synthétique explicite", "source_url": agency_url, "locator": "fixture/reference"})
        task_id = store.enqueue(batch, agency, url, "client", parent_task_id=source_task)
    record_page(store, store.one("SELECT * FROM tasks WHERE id=?", (task_id,)), html_page(url, '<h1>Client de fixture</h1>', fetched_at=now()))
    return batch, store.one("SELECT id FROM sites WHERE identity_key=?", (site_key(url),))["id"]


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in refresh fixtures"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def parent(self, agencies=(AGENCY_A,), **overrides):
        batch = self.store.create_batch({**configuration(), **overrides}, source="import")
        for agency in agencies:
            self.store.add_discovery(batch, "import", "fixture", {"url": agency})
        pages = fixtures(agencies)
        for page in pages.values():
            page["fetched_at"] = now()
        for target in (SHOP, CONTACT):
            pages[target]["text"] += '<meta name="generator" content="WordPress 6.8">'
        run_batch(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)
        return batch

    def client(self):
        return self.store.one("SELECT r.site_id,s.identity_key FROM relations r JOIN sites s ON s.id=r.site_id WHERE r.site_id IS NOT NULL")

    def selection(self, refresh):
        return self.store.batch(refresh)["config"]["refresh_selections"][0]

    def run_fixture(self, refresh, collector, **options):
        return run_refresh(self.store, refresh, collector=collector, progress=lambda _: None, **options)

    def latest_page(self, url, **changes):
        return html_page(url, '<h1>Réponse actualisée</h1><meta name="generator" content="Astro v5.0.0">', fetched_at=now(), **changes)

    def set_page(self, observation_id, page):
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET observed_at=?,page_json=? WHERE id=?", (page.get("fetched_at"), dumps(page), observation_id))

    def test_create_uses_existing_url_and_refreshes_recent_success_instead_of_cache(self):
        parent = self.parent()
        site = self.client()
        before = self.store.rows("SELECT * FROM observations ORDER BY id")
        batch = create_refresh(self.store, parent, [site["site_id"]])
        selected = self.selection(batch)
        self.assertIn(selected["url"], {SHOP, CONTACT})
        collector = FakeCollector({selected["url"]: self.latest_page(selected["url"])})
        summary = self.run_fixture(batch, collector)
        self.assertEqual(collector.calls, [selected["url"]])
        self.assertEqual(summary["batch"]["source"], "refresh")
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertEqual(summary["refresh"]["parent_batch_id"], parent)
        self.assertEqual(summary["refresh"]["limits"], REFRESH_LIMITS)
        self.assertEqual(summary["refresh"]["qualification"]["analyses"], 1)
        for observation in before:
            self.assertEqual(observation, self.store.one("SELECT * FROM observations WHERE id=?", (observation["id"],)))
        task = self.store.one("SELECT id FROM tasks WHERE batch_id=?", (batch,))
        edge = self.store.one("SELECT * FROM task_edges WHERE task_id=?", (task["id"],))
        self.assertEqual(edge["parent_task_id"], selected["origin_task_id"])
        self.assertEqual(json.loads(edge["evidence_json"])["origin_observation_id"], selected["origin_observation_id"])

    def test_preserves_claims_reviews_analyses_and_shared_site_from_two_agencies(self):
        parent = self.parent((AGENCY_A, AGENCY_B))
        qualify_batch(self.store, parent)
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "rejected", "Décision de fixture à conserver")
        old = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("claims", "reviews", "technical_analyses", "sites", "relations")}
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(batch)
        self.assertEqual(len(selected["relation_ids"]), 2)
        self.run_fixture(batch, FakeCollector({selected["url"]: self.latest_page(selected["url"])}))
        for table in ("claims", "reviews", "sites", "relations"):
            self.assertEqual(old[table], self.store.rows("SELECT * FROM " + table + " ORDER BY id"))
        for analysis in old["technical_analyses"]:
            self.assertEqual(analysis, self.store.one("SELECT * FROM technical_analyses WHERE id=?", (analysis["id"],)))
        self.assertEqual(len(self.store.rows("SELECT * FROM tasks WHERE batch_id=?", (batch,))), 1)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_recent_refusal_is_preserved_with_original_date_and_expiry(self):
        parent = self.parent()
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(batch)
        date = (datetime.now(timezone.utc) - timedelta(hours=27)).isoformat()
        page = self.latest_page(selected["url"], status=403, error="Refus HTTP 403")
        page["fetched_at"] = date
        self.set_page(selected["origin_observation_id"], page)
        original = self.store.one("SELECT * FROM observations WHERE id=?", (selected["origin_observation_id"],))
        collector = FakeCollector({})
        summary = self.run_fixture(batch, collector)
        self.assertEqual(collector.calls, [])
        self.assertEqual(summary["refresh"]["sites"][0]["observation"]["result"]["public_state"]["state"], "blocked")
        observation = self.store.one("SELECT o.* FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch,))
        self.assertEqual(observation["observed_at"], date)
        self.assertEqual(observation["raw_expires_at"], original["raw_expires_at"])
        self.assertEqual(json.loads(observation["page_json"])["reused_observation_id"], original["id"])

    def test_old_refusal_can_be_revisited_by_explicit_refresh(self):
        parent = self.parent()
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(batch)
        page = self.latest_page(selected["url"], status=403, error="Refus HTTP 403")
        page["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.set_page(selected["origin_observation_id"], page)
        collector = FakeCollector({selected["url"]: self.latest_page(selected["url"])})
        self.run_fixture(batch, collector)
        self.assertEqual(collector.calls, [selected["url"]])

    def test_challenge_and_uninterpretable_robots_are_not_retried(self):
        for error in ("Challenge anti-robot ; contenu non observé", "robots.txt illisible"):
            with self.subTest(error=error):
                parent = self.parent()
                batch = create_refresh(self.store, parent, [self.client()["site_id"]])
                selected = self.selection(batch)
                self.set_page(selected["origin_observation_id"], self.latest_page(selected["url"], error=error))
                self.run_fixture(batch, FakeCollector({}))

    def test_later_transport_error_does_not_cancel_a_recent_refusal(self):
        parent = self.parent()
        first = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(first)
        refused = self.latest_page(selected["url"], status=403, error="Refus HTTP 403")
        refused["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.set_page(selected["origin_observation_id"], refused)
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (first,))
        record_page(self.store, task, self.latest_page(selected["url"], status=None, error="DNS timeout"))
        second = create_refresh(self.store, first, [self.client()["site_id"]])
        self.run_fixture(second, FakeCollector({}))
        page = self.store.one("SELECT o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (second,))
        self.assertEqual(json.loads(page["page_json"])["status"], 403)

    def test_success_after_refusal_allows_later_explicit_refresh(self):
        parent = self.parent()
        first = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(first)
        refused = self.latest_page(selected["url"], status=403, error="Refus HTTP 403")
        refused["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.set_page(selected["origin_observation_id"], refused)
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (first,))
        record_page(self.store, task, self.latest_page(selected["url"]))
        second = create_refresh(self.store, first, [self.client()["site_id"]])
        collector = FakeCollector({selected["url"]: self.latest_page(selected["url"])})
        self.run_fixture(second, collector)
        self.assertEqual(collector.calls, [selected["url"]])

    def test_refusal_with_invalid_date_never_authorizes_a_new_request(self):
        parent = self.parent()
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(batch)
        refused = self.latest_page(selected["url"], status=403, error="Refus HTTP 403")
        refused["fetched_at"] = "date non comprise"
        self.set_page(selected["origin_observation_id"], refused)
        self.run_fixture(batch, FakeCollector({}))

    def test_resume_keeps_first_observation_and_does_not_repeat_paid_source(self):
        parent = self.parent()
        site = self.client()
        # Add a second synthetic client identity whose exact URL was already observed.
        agency = self.store.one("SELECT id FROM organizations")["id"]
        with self.store.transaction():
            source_task = self.store.enqueue(parent, agency, "https://other-client.example/", "client")
        task = self.store.one("SELECT * FROM tasks WHERE id=?", (source_task,))
        observation_id = record_page(self.store, task, self.latest_page(task["url"]))
        with self.store.transaction():
            self.store.claim(agency, observation_id, {"url": task["url"], "state": "candidate", "context": "Synthetic fixture", "locator": "fixture", "source_url": AGENCY_A})
        second_site = self.store.one("SELECT id FROM sites WHERE identity_key='https://other-client.example'")["id"]
        batch = create_refresh(self.store, parent, [site["site_id"], second_site])
        selected = self.store.batch(batch)["config"]["refresh_selections"]
        collector = FakeCollector({item["url"]: self.latest_page(item["url"]) for item in selected})
        summary = self.run_fixture(batch, collector, stop_after=1)
        self.assertEqual(summary["batch"]["state"], "paused")
        first_url = collector.calls[0]
        self.store.close()
        self.store = Store(self.path)
        resumed = FakeCollector({item["url"]: self.latest_page(item["url"]) for item in selected})
        summary = self.run_fixture(batch, resumed)
        self.assertNotIn(first_url, resumed.calls)
        self.assertFalse(summary["refresh"]["resume_required"])
        count = self.store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch,))["n"]
        self.run_fixture(batch, FakeCollector({}))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch,))["n"], count)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_network_budget_is_persistent_and_reserved_before_call(self):
        parent = self.parent()
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        config = self.store.batch(batch)["config"]
        config["max_gets"] = 1
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch))
        calls = []
        def collector(url, *, before_request, **options):
            self.assertEqual(options["max_requests"], 1)
            before_request(url)
            calls.append(url)
            before_request(url + "second-request")
            raise AssertionError("The second reservation must fail")
        summary = self.run_fixture(batch, collector)
        self.assertEqual(calls, [self.selection(batch)["url"]])
        self.assertEqual(summary["batch"]["state"], "limited")
        self.assertEqual(summary["http_attempts"], 1)
        summary = self.run_fixture(batch, FakeCollector({}))
        self.assertEqual(summary["batch"]["state"], "limited")
        self.assertEqual(summary["http_attempts"], 1)

    def test_elapsed_time_budget_is_not_reset_on_resume(self):
        parent = self.parent()
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET elapsed_seconds=180 WHERE id=?", (batch,))
        for _ in range(2):
            summary = self.run_fixture(batch, FakeCollector({}))
            self.assertEqual(summary["batch"]["state"], "limited")
            self.assertGreaterEqual(summary["batch"]["elapsed_seconds"], 180)
            self.assertEqual(summary["http_attempts"], 0)

    def test_interrupted_running_task_is_recovered_without_erasing_api_reservations(self):
        parent = self.parent()
        # Existing successful and indeterminate API entries are never repeated.
        call, _ = self.store.reserve_api(parent, "search", "fixture-paid", "0.002")
        self.store.finish_api(call["id"], result={"cost_usd": "0.002"})
        call, _ = self.store.reserve_api(parent, "search", "fixture-unknown", "0.002")
        self.store.finish_api(call["id"], error="timeout fixture", indeterminate=True)
        totals = self.store.api_totals()
        api_calls = self.store.rows("SELECT * FROM api_calls ORDER BY id")
        batch = create_refresh(self.store, parent, [self.client()["site_id"]])
        selected = self.selection(batch)
        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_fixture(batch, interrupted)
        self.assertEqual(self.store.batch(batch)["state"], "interrupted")
        self.assertEqual(self.store.one("SELECT state,attempts FROM tasks WHERE batch_id=?", (batch,)), {"state": "running", "attempts": 1})
        summary = self.run_fixture(batch, FakeCollector({selected["url"]: self.latest_page(selected["url"])}))
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?", (batch,))["attempts"], 2)
        self.assertEqual(self.store.api_totals(), totals)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls ORDER BY id"), api_calls)

    def test_selection_validation_and_read_only_report(self):
        parent = self.parent()
        site_id = self.client()["site_id"]
        count = self.store.one("SELECT COUNT(*) AS n FROM batches")["n"]
        for selected in ([], [0], [True], [2 ** 63], ["https://arbitrary.example/"], [99999], [site_id] * 11):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                create_refresh(self.store, parent, selected)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM batches")["n"], count)
        batch = create_refresh(self.store, parent, [site_id, site_id])
        self.assertEqual(len(self.selection(batch)["relation_ids"]), 1)
        before = self.store.db.total_changes
        report = refresh_report(self.store, batch)
        self.assertEqual(self.store.db.total_changes, before)
        self.assertTrue(report["resume_required"])
        self.assertIsNone(report["sites"][0]["observation"]["result"])
        with self.assertRaises(ValueError):
            self.run_fixture(parent, FakeCollector({}))

    def test_global_selection_preserves_distinct_provenances_in_one_bounded_batch(self):
        first = self.parent()
        first_site = self.client()["site_id"]
        second, second_site = additional_parent(self.store)
        relation = self.store.one("SELECT id FROM relations WHERE site_id=?", (first_site,))["id"]
        self.store.review(relation, "rejected", "Décision à conserver malgré la sélection explicite")
        before = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("sites", "relations", "claims", "reviews")}
        batch = create_refresh(self.store, "all", [first_site, second_site])
        config = self.store.batch(batch)["config"]
        self.assertEqual(config["selection_scope"], "global_corpus")
        self.assertEqual(config["city"], "Tous les sites")
        self.assertEqual(config["geography_policy"], "per_site_provenance")
        self.assertEqual(config["parent_batch_id"], "all")
        self.assertEqual(config["provenance_batch_id"], "all")
        self.assertEqual(config["provenance_batch_ids"], sorted([first, second]))
        self.assertEqual(config["max_cost_usd"], "0.05")
        self.assertEqual({key: config[key] for key in REFRESH_LIMITS}, REFRESH_LIMITS)
        self.assertEqual(len(self.store.rows("SELECT * FROM tasks WHERE batch_id=?", (batch,))), 2)
        for selected in config["refresh_selections"]:
            task = self.store.one("SELECT * FROM tasks WHERE batch_id=? AND url=?", (batch, selected["url"]))
            edges = self.store.rows("SELECT * FROM task_edges WHERE task_id=?", (task["id"],))
            self.assertIn(selected["origin_task_id"], {edge["parent_task_id"] for edge in edges})
            for claim in selected["claim_sources"]:
                self.assertIn(claim["task_id"], {edge["parent_task_id"] for edge in edges})
                original = self.store.one("SELECT observation_id FROM claims WHERE id=?", (claim["claim_id"],))
                self.assertEqual(claim["observation_id"], original["observation_id"])
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table + " ORDER BY id"), rows)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_global_same_identity_keeps_all_claims_without_duplicate_fetch_task(self):
        first = self.parent()
        site_id = self.client()["site_id"]
        second, same_site = additional_parent(self.store, "https://client.example/new-page/")
        self.assertEqual(site_id, same_site)
        batch = create_refresh(self.store, "all", [site_id, site_id])
        selected = self.selection(batch)
        self.assertEqual(selected["provenance_batch_ids"], sorted([first, second]))
        self.assertEqual(len(selected["relation_ids"]), 2)
        self.assertEqual({item["batch_id"] for item in selected["claim_sources"]}, {first, second})
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=?", (batch,))["n"], 1)

    def test_global_resume_keeps_completed_visit_configuration_and_shared_get_limit(self):
        self.parent()
        first_site = self.client()["site_id"]
        _, second_site = additional_parent(self.store)
        batch = create_refresh(self.store, "all", [first_site, second_site])
        config = self.store.batch(batch)["config"]
        pages = {item["url"]: self.latest_page(item["url"]) for item in config["refresh_selections"]}
        first = FakeCollector(pages)
        result = self.run_fixture(batch, first, stop_after=1)
        self.assertEqual(result["batch"]["state"], "paused")
        self.store.close()
        self.store = Store(self.path)
        second = FakeCollector(pages)
        result = self.run_fixture(batch, second)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(len(second.calls), 1)
        self.assertNotEqual(first.calls, second.calls)
        self.assertEqual(self.store.batch(batch)["config"], config)
        self.assertEqual(len(result["refresh"]["sites"]), 2)
        limited = create_refresh(self.store, "all", [first_site, second_site])
        limits = self.store.batch(limited)["config"]
        limits["max_gets"] = 1
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(limits), limited))
        calls = []
        def collector(url, *, before_request, **options):
            before_request(url)
            calls.append(url)
            return pages[url]
        result = self.run_fixture(limited, collector)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["http_attempts"], 1)
        self.assertEqual(self.run_fixture(limited, FakeCollector({}))["http_attempts"], 1)

    def test_global_child_keeps_parent_subset_and_original_authorized_contexts(self):
        first = self.parent()
        site_id = self.client()["site_id"]
        parent = create_refresh(self.store, "all", [site_id])
        second, _ = additional_parent(self.store, "https://client.example/latest/")
        _, other_site = additional_parent(self.store)
        child = create_refresh(self.store, parent, [site_id], source="front_check")
        config = self.store.batch(child)["config"]
        self.assertEqual(config["parent_batch_id"], parent)
        self.assertEqual(config["provenance_batch_ids"], [first])
        self.assertNotIn(second, config["provenance_batch_ids"])
        self.assertEqual(config["refresh_selections"][0]["origin_batch_id"], first)
        with self.assertRaises(ValueError):
            create_refresh(self.store, parent, [other_site])

    def test_global_business_context_keeps_target_and_assessment_sources(self):
        from wp_public_triage.business import business_configuration, run_business
        from wp_public_triage.tests.test_business import BusinessClient
        from wp_public_triage.tests.test_business_views import business_pages
        from wp_public_triage.business_review import review_business
        first = self.parent()
        first_site = self.client()["site_id"]
        url = "https://business-client.example/"
        direct = self.store.create_batch({**business_configuration(activity="plombier"), "poll_seconds": 0}, source="business")
        run_business(self.store, direct, client=BusinessClient(items=[{"url": url, "title": "Plomberie Acme Lyon", "rank": 1}]),
                     collector=FakeCollector(business_pages(url)), progress=lambda _: None)
        target = self.store.one("SELECT * FROM business_targets WHERE batch_id=?", (direct,))
        review_business(self.store, target["id"], "accepted", "Décision business de fixture à conserver")
        before = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("sites", "relations", "claims", "business_targets", "business_assessments", "business_reviews")}
        totals = self.store.api_totals()
        batch = create_refresh(self.store, "all", [first_site, target["site_id"]])
        selected = next(item for item in self.store.batch(batch)["config"]["refresh_selections"] if item["site_id"] == target["site_id"])
        self.assertEqual(selected["business_target_ids"], [target["id"]])
        self.assertEqual(selected["business_target_id"], target["id"])
        self.assertEqual(selected["provenance_batch_ids"], [direct])
        self.assertEqual(selected["claim_ids"], [])
        self.assertTrue(selected["business_sources"])
        self.assertEqual(self.store.api_totals(), totals)
        for table, records in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table + " ORDER BY id"), records)

    def test_global_orphan_and_excluded_business_do_not_authorize_collection(self):
        from wp_public_triage.business import business_configuration
        direct = self.store.create_batch(business_configuration(activity="plombier"), source="business")
        url = "https://orphan.example/"
        with self.store.transaction():
            organization = self.store.agency(url, "Orphelin")
            site_id = self.store.site(url)
            task = self.store.enqueue(direct, organization, url, "client")
        record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), self.latest_page(url))
        before = self.store.one("SELECT COUNT(*) AS n FROM batches")["n"]
        with self.assertRaises(ValueError):
            create_refresh(self.store, "all", [site_id])
        with self.store.transaction():
            self.store.db.execute("INSERT INTO business_targets(batch_id,site_id,organization_id) VALUES (?,?,?)", (direct, site_id, organization))
        # An unproven target with no eligible discovery is excluded by the same
        # business_report policy used by ordinary refresh creation.
        with self.assertRaises(ValueError):
            create_refresh(self.store, "all", [site_id])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM batches")["n"], before)

    def test_global_automatically_excluded_claims_do_not_authorize_a_new_batch(self):
        parent = self.parent()
        site_id = self.client()["site_id"]
        with self.store.transaction():
            for claim in self.store.rows("SELECT c.* FROM claims c JOIN relations r ON r.id=c.relation_id WHERE r.site_id=?", (site_id,)):
                cursor = self.store.db.execute("INSERT OR IGNORE INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json) VALUES (?,?,?,?)",
                                               (claim["observation_id"], "exclude-global-fixture", now(), "{}"))
                analysis = self.store.one("SELECT id FROM extraction_history WHERE observation_id=? AND extractor_version='exclude-global-fixture'", (claim["observation_id"],))["id"]
                self.store.db.execute("INSERT INTO claim_assessments(claim_id,analysis_id,state,reason,assessed_at) VALUES (?,?,?,?,?)", (claim["id"], analysis, "excluded", "Fixture", now()))
        count = self.store.one("SELECT COUNT(*) AS n FROM batches")["n"]
        for selection in ([site_id], [], [True], ["https://arbitrary.example/"], [site_id] * 11):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                create_refresh(self.store, "all", selection)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM batches")["n"], count)

    def test_global_front_check_reuses_the_same_selection_and_html_limits(self):
        from wp_public_triage.front import create_front_check
        self.parent()
        first_site = self.client()["site_id"]
        _, second_site = additional_parent(self.store)
        batch = create_front_check(self.store, "all", [first_site, second_site])
        value = self.store.batch(batch)
        self.assertEqual(value["source"], "front_check")
        self.assertEqual(value["config"]["selection_scope"], "global_corpus")
        self.assertEqual({key: value["config"][key] for key in REFRESH_LIMITS}, REFRESH_LIMITS)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=?", (batch,))["n"], 2)


if __name__ == "__main__":
    unittest.main()
