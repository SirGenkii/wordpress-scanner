"""Concurrent admission, shared quotas, dated proofs and interruption recovery."""
from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from wp_public_triage.collection import host_key
from wp_public_triage.parallel_collection import run_pending_pages
from wp_public_triage.paths import create_path_check, run_path_check
from wp_public_triage.pipeline import configuration, record_page, run_batch
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import BudgetExceeded, Store, now
from wp_public_triage.tests.test_pipeline import fixtures, html_page, AGENCY_A, AGENCY_B
from wp_public_triage.tests.test_refresh import additional_parent


class DeferredPages:
    """A controlled transport; only the caller's real ledger hook can spend GETs."""
    def __init__(self, pages=None, delays=None, reserve=False):
        self.pages, self.delays, self.reserve = pages or {}, delays or {}, reserve
        self.active, self.started, self.finished, self.handles = {}, [], [], []
        self.peak = 0

    def __call__(self, url, *, before_request, seconds, max_requests):
        owner = self
        host = host_key(url)
        if host in self.active:
            raise AssertionError("Two visits to the same host overlap")
        self.started.append(url)
        self.active[host] = url
        self.peak = max(self.peak, len(self.active))

        class Handle:
            closed = False
            def __init__(self):
                self.result = None
                self.ready = time.monotonic() + owner.delays.get(url, .025)

            def poll(self, timeout=0):
                if self.result is not None:
                    return self.result
                if time.monotonic() < self.ready:
                    return None
                # Deliberately reserve after admission, reproducing slow child
                # startup. The scheduler must not over-admit against one GET.
                if owner.reserve:
                    before_request(url)
                self.result = deepcopy(owner.pages.get(url) or html_page(url, '<h1>Public fixture</h1>', fetched_at=now()))
                owner.finished.append(url)
                return self.result

            def close(self):
                if not self.closed:
                    self.closed = True
                    owner.active.pop(host, None)

        handle = Handle()
        self.handles.append(handle)
        return handle


class ParallelCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'triage.sqlite3')
        self.addCleanup(self.store.close)
        network = patch('socket.create_connection', side_effect=AssertionError('No real network'))
        network.start(); self.addCleanup(network.stop)
        with self.store.transaction():
            self.batch_id = self.store.create_batch({**configuration(), 'task_seconds': 2, 'max_seconds': 30}, source='import')
            self.agency = self.store.agency(AGENCY_A, 'Synthetic agency')

    def enqueue(self, urls):
        with self.store.transaction():
            return [self.store.enqueue(self.batch_id, self.agency, url, 'client') for url in urls]

    def run_pages(self, factory, *, completed=None, cached=None, **options):
        return run_pending_pages(self.store, self.store.batch(self.batch_id), deadline=time.monotonic() + 10,
                                 progress=lambda _: None, cached_page=cached or (lambda task: None),
                                 completed=completed or (lambda task, page: record_page(self.store, task, page)),
                                 concurrency=options.pop('concurrency', 2), start=factory, **options)

    def test_distinct_hosts_overlap_aliases_serialize_and_out_of_order_results_keep_tasks(self):
        urls = ['https://a.example/one', 'https://www.a.example/two', 'https://b.example/']
        self.enqueue(urls)
        factory = DeferredPages(delays={urls[0]: .07, urls[2]: .01})
        self.assertEqual(self.run_pages(factory), 3)
        self.assertEqual(factory.peak, 2)
        self.assertLess(factory.started.index(urls[2]), factory.started.index(urls[1]))
        self.assertEqual(factory.finished[0], urls[2])
        rows = self.store.rows('SELECT t.url,o.page_json FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=?', (self.batch_id,))
        self.assertEqual({r['url'] for r in rows}, set(urls))
        self.assertTrue(all(h.closed for h in factory.handles))
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_one_remaining_get_admits_one_child_and_keeps_other_attempts_pending(self):
        urls = ['https://a.example/', 'https://b.example/', 'https://c.example/', 'https://d.example/']
        self.enqueue(urls)
        with self.store.transaction():
            import json
            config = self.store.batch(self.batch_id)['config']; config['max_gets'] = 1
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (json.dumps(config), self.batch_id))
        factory = DeferredPages(reserve=True)
        with self.assertRaises(BudgetExceeded):
            self.run_pages(factory, concurrency=4)
        self.assertEqual(factory.started, urls[:1])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM http_calls')['n'], 1)
        tasks = self.store.rows('SELECT state,attempts FROM tasks WHERE batch_id=? ORDER BY id', (self.batch_id,))
        self.assertEqual([(r['state'], r['attempts']) for r in tasks], [('done', 1), ('pending', 0), ('pending', 0), ('pending', 0)])

    def test_stop_after_bounds_starts_not_only_results(self):
        self.enqueue(['https://a.example/', 'https://b.example/', 'https://c.example/'])
        factory = DeferredPages()
        self.assertEqual(self.run_pages(factory, concurrency=4, stop_after=1), 1)
        self.assertEqual(len(factory.started), 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE state='pending'")['n'], 2)

    def test_interrupt_joins_every_child_and_resume_preserves_committed_proof(self):
        urls = ['https://a.example/', 'https://b.example/']
        self.enqueue(urls)
        factory = DeferredPages(delays={urls[0]: .01, urls[1]: .5})
        def interrupted(task, page):
            record_page(self.store, task, page)
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_pages(factory, completed=interrupted)
        self.assertTrue(all(h.closed for h in factory.handles))
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 1)
        self.store.recover(self.batch_id)
        resumed = DeferredPages()
        self.assertEqual(self.run_pages(resumed), 1)
        self.assertEqual(resumed.started, urls[1:])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 2)

    def test_cached_refusal_does_not_launch_a_child(self):
        urls = ['https://a.example/', 'https://b.example/']
        self.enqueue(urls)
        factory = DeferredPages()
        refusal = html_page(urls[0], '', status=403, error='Accès refusé', fetched_at=now())
        self.assertEqual(self.run_pages(factory, cached=lambda task: refusal if task['url'] == urls[0] else None), 2)
        self.assertEqual(factory.started, urls[1:])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 2)

    def test_parallel_agency_pipeline_discovers_links_and_preserves_two_provenances(self):
        with self.store.transaction():
            agencies = [self.agency, self.store.agency(AGENCY_B, 'Second agency')]
            for agency, url in zip(agencies, [AGENCY_A, AGENCY_B]):
                self.store.enqueue(self.batch_id, agency, url, 'agency')
        set_limits(self.store, {'public_http_concurrency': 2})
        pages = fixtures((AGENCY_A, AGENCY_B))
        for page in pages.values():
            page['fetched_at'] = now()
        factory = DeferredPages(pages)
        with patch('wp_public_triage.collection.start_collection', side_effect=factory):
            result = run_batch(self.store, self.batch_id, progress=lambda _: None)
        self.assertEqual(result['batch']['state'], 'complete')
        self.assertEqual(factory.peak, 2)
        self.assertGreaterEqual(self.store.one('SELECT COUNT(*) n FROM claims')['n'], 2)
        self.assertEqual(self.store.one('SELECT COUNT(DISTINCT agency_id) n FROM relations')['n'], 2)

    def test_parallel_paths_keep_published_link_proofs_and_error_separation(self):
        roots = ['https://a.example/', 'https://b.example/']
        ids = [additional_parent(self.store, url)[1] for url in roots]
        batch = create_path_check(self.store, 'all', ids)
        set_limits(self.store, {'public_http_concurrency': 2})
        body = '<meta name="generator" content="WordPress"><h1>Public fixture</h1><a href="/contact/">Contact</a>'
        pages = {url: html_page(url, body, fetched_at=now()) for url in roots}
        pages.update({url + 'contact/': html_page(url + 'contact/', '<h1>Erreur publique</h1>', status=status, fetched_at=now())
                      for url, status in zip(roots, [404, 500])})
        factory = DeferredPages(pages)
        claims = self.store.rows('SELECT * FROM claims')
        with patch('wp_public_triage.collection.start_collection', side_effect=factory):
            report = run_path_check(self.store, batch, progress=lambda _: None)
        self.assertEqual(report['state'], 'complete')
        self.assertEqual(factory.peak, 2)
        self.assertEqual(report['summary']['observed_pages'], 4)
        broken = [p for p in report['pages'] if p['status'] in [404, 500]]
        self.assertEqual(len(broken), 2)
        for page in broken:
            self.assertEqual(page['edges'][0]['evidence']['anchor'], 'Contact')
            self.assertIsNotNone(page['edges'][0]['evidence']['source_observation_id'])
        self.assertEqual(self.store.rows('SELECT * FROM claims'), claims)

    def test_deadline_is_checked_between_slow_exclusions(self):
        self.enqueue(['https://a.example/', 'https://b.example/'])
        def slow_skip(task):
            time.sleep(.03)
            with self.store.transaction():
                self.store.db.execute("UPDATE tasks SET state='skipped' WHERE id=?", (task['id'],))
            return True
        factory = DeferredPages()
        with self.assertRaises(BudgetExceeded):
            run_pending_pages(self.store, self.store.batch(self.batch_id), deadline=time.monotonic() + .02,
                              progress=lambda _: None, cached_page=lambda _: None,
                              completed=lambda task, page: None, concurrency=2,
                              should_skip=slow_skip, start=factory)
        self.assertEqual(factory.started, [])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE state='pending'")['n'], 1)


if __name__ == '__main__':
    unittest.main()
