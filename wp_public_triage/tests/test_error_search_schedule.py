"""Error-page verification cooperates with the managed scheduler and quotas."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.collection_schedule import collection_schedule
from wp_public_triage.error_search import create_error_search, run_error_search
from wp_public_triage.pipeline import record_page
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_business import BusinessClient
from wp_public_triage.tests.test_error_search import FATAL
from wp_public_triage.tests.test_parallel_collection import DeferredPages
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


class ErrorSearchScheduleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No live network in error fixtures"))
        network.start()
        self.addCleanup(network.stop)

    def source(self, count=2, **changes):
        urls = [f"https://error-business-{number}.example/" for number in range(count)]
        client = BusinessClient(items=[{"url": url, "title": "Entreprise"} for url in urls])
        pages = {url: html_page(url, FATAL, fetched_at=now()) for url in urls}
        batch = create_error_search(self.store, new=True)
        if changes:
            config = {**self.store.batch(batch)["config"], **changes}
            with self.store.transaction():
                self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch))
        return batch, urls, client, pages

    def run_source(self, batch, client, **options):
        return run_error_search(self.store, batch, client=client, progress=lambda _: None, **options)

    def test_managed_single_visit_pool_yields_after_eight_pages_and_resumes_without_reposting(self):
        batch, urls, client, pages = self.source(count=10)
        config = deepcopy(self.store.batch(batch)["config"])
        transport = DeferredPages(pages, reserve=True)
        checkpoints = []

        def while_downloading(store):
            self.assertFalse(store.db.in_transaction)
            self.assertEqual(len(transport.active), 1)
            checkpoints.append(len(transport.started))

        with patch("wp_public_triage.collection.start_collection", side_effect=transport), \
                collection_schedule(while_downloading, pages=8):
            first = self.run_source(batch, client)
            self.assertEqual(first["state"], "paused")
            self.assertEqual(transport.started, urls[:8])
            self.assertEqual(first["summary"]["targets"], 8)
            self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=? AND state='pending'", (batch,))["n"], 2)
            second = self.run_source(batch, client)

        self.assertEqual(second["state"], "complete")
        self.assertTrue(checkpoints)
        self.assertEqual(transport.peak, 1)
        self.assertEqual(transport.started, urls)
        self.assertTrue(all(handle.closed for handle in transport.handles))
        self.assertEqual((client.accounts, client.submissions, client.polls, client.reads), (1, 1, 1, 1))
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 10)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 10)
        self.assertEqual(self.store.batch(batch)["config"], config)
        self.assertIsNone(self.store.batch(batch)["active_started_at"])

    def test_injected_collectors_keep_their_path_and_respect_the_managed_page_cap(self):
        batch, urls, client, pages = self.source(count=10)
        collector = FakeCollector(pages)
        with patch("wp_public_triage.collection.start_collection", side_effect=AssertionError("Injected collectors stay synchronous")), \
                collection_schedule(lambda _: None, pages=8):
            first = self.run_source(batch, client, collector=collector, stop_after=50)
            self.assertEqual(first["state"], "paused")
            self.assertEqual(collector.calls, urls[:8])
            second = self.run_source(batch, client, collector=collector)
        self.assertEqual(second["state"], "complete")
        self.assertEqual(collector.calls, urls)
        self.assertEqual(client.submissions, 1)

    def test_parallel_received_pages_keep_editorial_exclusions_and_exact_provenance(self):
        batch, urls, client, pages = self.source(count=3)
        pages[urls[1]] = html_page(urls[1], "<title>How to fix PHP errors</title><article>" + FATAL + "</article>", fetched_at=now())
        pages[urls[2]] = html_page(urls[2], "Forbidden", status=403, error="refus HTTP 403", fetched_at=now())
        transport = DeferredPages(pages, reserve=True)
        set_limits(self.store, {"public_http_concurrency": 2})
        with patch("wp_public_triage.collection.start_collection", side_effect=transport):
            result = self.run_source(batch, client)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(transport.peak, 2)
        self.assertEqual(result["summary"]["targets"], 2)
        self.assertEqual(result["summary"]["received_page_selection"], {"public_error_candidate": 2, "editorial_candidate": 1})
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM task_edges WHERE discovery_id IS NOT NULL")["n"], 3)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 3)
        for selection in result["page_selections"]:
            observation = self.store.one("SELECT t.url FROM observations o JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (selection["observation_id"],))
            self.assertIn(observation["url"], urls)
        self.assertEqual(self.store.rows("SELECT * FROM relations"), [])
        self.assertEqual(self.store.rows("SELECT * FROM claims"), [])

    def test_shared_get_cap_does_not_spend_an_attempt_on_the_next_candidate(self):
        batch, urls, client, pages = self.source(max_gets=1)
        transport = DeferredPages(pages, reserve=True)
        set_limits(self.store, {"public_http_concurrency": 2})
        with patch("wp_public_triage.collection.start_collection", side_effect=transport):
            result = self.run_source(batch, client)
        self.assertEqual(result["state"], "limited")
        self.assertEqual(transport.started, urls[:1])
        pending = self.store.one("SELECT state,attempts FROM tasks WHERE batch_id=? AND url=?", (batch, urls[1]))
        self.assertEqual(pending, {"state": "pending", "attempts": 0})
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch,))["n"], 1)
        self.assertEqual(client.submissions, 1)

    def test_pool_interruption_joins_children_and_recovers_a_committed_candidate_without_refetching(self):
        batch, urls, client, pages = self.source()
        transport = DeferredPages(pages, delays={urls[0]: .01, urls[1]: .5}, reserve=True)
        set_limits(self.store, {"public_http_concurrency": 2})

        def interrupt_after_observation(store, task, page):
            record_page(store, {**task, "kind": "client"}, page)
            raise KeyboardInterrupt

        with patch("wp_public_triage.collection.start_collection", side_effect=transport), \
                patch("wp_public_triage.error_search._record_candidate", side_effect=interrupt_after_observation):
            with self.assertRaises(KeyboardInterrupt):
                self.run_source(batch, client)
        self.assertTrue(all(handle.closed for handle in transport.handles))
        self.assertEqual(self.store.batch(batch)["state"], "interrupted")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 1)

        resumed = DeferredPages(pages, reserve=True)
        with patch("wp_public_triage.collection.start_collection", side_effect=resumed):
            result = self.run_source(batch, client)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(resumed.started, urls[1:])
        self.assertEqual(result["summary"]["targets"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 2)
        self.assertEqual(client.submissions, 1)


if __name__ == "__main__":
    unittest.main()
