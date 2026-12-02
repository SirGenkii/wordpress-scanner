"""Business and refresh workflows preserve their policies with parallel pages."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import business_configuration, run_business
from wp_public_triage.business_review import review_business
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.public_business_links import PublicBusinessReservation, create_public_business_links
from wp_public_triage.refresh import create_refresh, run_refresh
from wp_public_triage.storage import Store, now, site_key
from wp_public_triage.tests import test_public_business_links as public_fixtures
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


A = "https://first-business.example/"
B = "https://second-business.example/"


def page(url, **changes):
    text = changes.pop("text", '<meta name="generator" content="WordPress 6.7">'
                       '<h1>Maison Exemple</h1><p>Entreprise de plomberie et camping.</p>'
                       '<address>12 rue Exemple, 29000 Quimper</address>')
    return html_page(url, text, fetched_at=now(), **changes)


class PendingPage:
    def __init__(self, value):
        self.value, self.closed = value, False

    def poll(self, timeout):
        return deepcopy(self.value)

    def close(self):
        self.closed = True


class PageStarts:
    def __init__(self, pages, hook=None):
        self.pages, self.hook = pages, hook
        self.urls, self.handles, self.reservations, self.peak = [], [], [], 0

    def __call__(self, url, *, seconds, max_requests, before_request):
        if seconds <= 0 or not 1 <= max_requests <= 18:
            raise AssertionError("Invalid collection bounds")
        self.urls.append(url)
        self.reservations.append(before_request)
        before_request(url)
        if self.hook:
            self.hook(url)
        handle = PendingPage(self.pages[url])
        self.handles.append(handle)
        self.peak = max(self.peak, sum(not item.closed for item in self.handles))
        return handle


class ParallelWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network in parallel fixtures"))
        network.start()
        self.addCleanup(network.stop)
        set_limits(self.store, {"public_http_concurrency": 2})

    def business(self, urls=(A, B), **limits):
        config = {**business_configuration("Quimper", "plombier"), "max_business_pages": 1, **limits}
        batch = self.store.create_batch(config, source="business")
        for url in urls:
            self.store.add_discovery(batch, "fixture", config["queries"][0], {"url": url, "title": "Maison Exemple"})
        return batch

    def run_business_pages(self, batch, starts, **options):
        # Existing synthetic discoveries isolate public collection from paid search.
        with patch("wp_public_triage.business.discover_agencies"), \
                patch("wp_public_triage.collection.start_collection", side_effect=starts):
            return run_business(self.store, batch, client=object(), progress=lambda _: None, **options)

    def test_business_collects_two_hosts_and_keeps_unknown_identity_and_discovery_provenance(self):
        batch = self.business()
        config = deepcopy(self.store.batch(batch)["config"])
        before_api = self.store.api_totals()
        starts = PageStarts({A: page(A), B: page(B, status=403, error="refus HTTP 403", text="Forbidden")})
        result = self.run_business_pages(batch, starts)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(starts.peak, 2)
        self.assertEqual(starts.urls, [A, B])
        self.assertTrue(all(handle.closed for handle in starts.handles))
        self.assertEqual(self.store.api_totals(), before_api)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 2)
        target = next(item for item in result["business"]["targets"] if item["site"] == site_key(B))
        self.assertEqual(target["identity_state"], "candidate")
        self.assertEqual(target["activity_state"], "unknown")
        self.assertEqual(target["location_state"], "unknown")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM task_edges WHERE discovery_id IS NOT NULL")["n"], 2)
        self.assertEqual(self.store.batch(batch)["config"], config)
        self.assertIsNone(self.store.batch(batch)["active_started_at"])

    def test_business_stop_after_and_resume_do_not_start_or_reserve_the_next_page_early(self):
        batch = self.business()
        starts = PageStarts({A: page(A), B: page(B)})
        first = self.run_business_pages(batch, starts, stop_after=1)
        self.assertEqual(first["batch"]["state"], "paused")
        self.assertEqual(starts.urls, [A])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 1)
        second = self.run_business_pages(batch, starts)
        self.assertEqual(second["batch"]["state"], "complete")
        self.assertEqual(starts.urls, [A, B])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 2)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_business_shared_get_limit_keeps_remaining_page_pending(self):
        batch = self.business(max_gets=1)
        starts = PageStarts({A: page(A), B: page(B)})
        result = self.run_business_pages(batch, starts)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(starts.urls, [A])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 1)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE batch_id=? AND url=?", (batch, B))["state"], "pending")

    def test_refresh_reuses_recent_refusal_and_preserves_both_parent_provenances(self):
        parent_a, site_a = additional_parent(self.store, A)
        _, site_b = additional_parent(self.store, B)
        prior = create_refresh(self.store, parent_a, [site_a])
        run_refresh(self.store, prior, collector=FakeCollector({A: page(A, status=403, error="refus HTTP 403", text="Forbidden")}),
                    progress=lambda _: None)
        self.store.reserve_api(parent_a, "fixture", "prior-ledger", ".0006")
        before_api = self.store.api_totals()
        old = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id")
               for table in ("claims", "reviews", "sites", "relations")}
        batch = create_refresh(self.store, "all", [site_a, site_b])
        selected = deepcopy(self.store.batch(batch)["config"]["refresh_selections"])
        starts = PageStarts({B: page(B)})
        with patch("wp_public_triage.collection.start_collection", side_effect=starts):
            result = run_refresh(self.store, batch, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(starts.urls, [B])
        self.assertEqual(self.store.api_totals(), before_api)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 1)
        for table, values in old.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table + " ORDER BY id"), values)
        self.assertEqual(self.store.batch(batch)["config"]["refresh_selections"], selected)
        reused = self.store.one("SELECT o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?", (batch, A))
        saved = json.loads(reused["page_json"])
        self.assertEqual(saved["status"], 403)
        self.assertIn("reused_observation_id", saved)

    def test_refresh_downloads_two_known_hosts_and_keeps_exact_source_edges(self):
        _, site_a = additional_parent(self.store, A)
        _, site_b = additional_parent(self.store, B)
        batch = create_refresh(self.store, "all", [site_a, site_b])
        starts = PageStarts({A: page(A), B: page(B)})
        edges = self.store.rows("SELECT * FROM task_edges WHERE task_id IN (SELECT id FROM tasks WHERE batch_id=?) ORDER BY id", (batch,))
        with patch("wp_public_triage.collection.start_collection", side_effect=starts):
            result = run_refresh(self.store, batch, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(starts.peak, 2)
        self.assertEqual(starts.urls, [A, B])
        self.assertEqual(self.store.rows("SELECT * FROM task_edges WHERE task_id IN (SELECT id FROM tasks WHERE batch_id=?) ORDER BY id", (batch,)), edges)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertIsNone(self.store.batch(batch)["active_started_at"])

    def test_imported_business_rechecks_human_permissions_before_admitting_each_site(self):
        listing = public_fixtures.PublicBusinessLinksTests()
        listing.store = self.store
        observations = [listing.source(A), listing.source(B)]
        manifest = create_public_business_links(self.store, observations)
        batch = manifest["children"][0]["batch_id"]

        def reject_second(_url):
            target = self.store.one("SELECT id FROM business_targets WHERE batch_id=? AND site_id=(SELECT id FROM sites WHERE identity_key=?)", (batch, site_key(B)))
            review_business(self.store, target["id"], "rejected", "Fixture: exclude before admission")

        starts = PageStarts({A: page(A)}, hook=reject_second)
        with patch("wp_public_triage.collection.start_collection", side_effect=starts):
            result = run_business(self.store, batch, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(starts.urls, [A])
        self.assertIsInstance(starts.reservations[0], PublicBusinessReservation)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE batch_id=? AND url=?", (batch, B))["state"], "skipped")
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 1)


if __name__ == "__main__":
    unittest.main()
