"""Managed discovery continues into scoped, durable public path checks."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import _load, wordpress_anomaly_report
from wp_public_triage.business import business_configuration, run_business
from wp_public_triage.business_review import review_business
from wp_public_triage.corpus_expansion import _save as save_plan, report as plan_report
from wp_public_triage.front import analyze_front_batch
from wp_public_triage.management import create_campaign, get_job
from wp_public_triage.management_worker import _dispatch, _new_campaign, _prepare_campaign_path_child
from wp_public_triage.paths import run_path_check
from wp_public_triage.pipeline import record_page
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_anomaly_campaign import BODY
from wp_public_triage.tests.test_business import BusinessClient
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


class CampaignPathChecksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'triage.sqlite3')
        self.addCleanup(self.store.close)
        network = patch('socket.create_connection', side_effect=AssertionError('No live network'))
        network.start(); self.addCleanup(network.stop)
        self.reports = patch('wp_public_triage.research_runner.update_reports',
                             side_effect=lambda store, **_: wordpress_anomaly_report(store))
        self.reports.start(); self.addCleanup(self.reports.stop)
        self.clients = []
        set_limits(self.store, {'max_pages_per_site': 20})

    def site(self, url, *, wordpress=True):
        parent, site_id = additional_parent(self.store, url)
        row = self.store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client'", (parent,))
        at = now()
        with self.store.transaction():
            self.store.db.execute('UPDATE observations SET observed_at=?,page_json=? WHERE id=?',
                                  (at, dumps(html_page(url, BODY if wordpress else '<h1>Public fixture</h1>', fetched_at=at)), row['id']))
            self.store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (parent,))
        qualify_batch(self.store, parent); analyze_front_batch(self.store, parent)
        return parent, site_id

    def ready_campaign(self, sources, *, channel='agency', pages=20, **limits):
        payload = {'name': 'Managed fixture', 'channel': channel, 'cities': ['Lyon'],
                   'limits': {'pages_per_site': pages, 'max_gets': 100, 'max_seconds': 500, 'task_seconds': 7, **limits}}
        if channel == 'business':
            payload['activity'] = 'plombier'
        job = create_campaign(self.store, payload)
        campaign_id = _new_campaign(self.store, job)
        plan = plan_report(self.store, campaign_id)
        plan.update(state='complete', current_step=None,
                    steps=[{'kind': 'business' if self.store.batch(batch)['source'] == 'business' else 'search',
                            'batch_id': batch, 'state': 'complete', 'cities': ['Lyon']} for batch in sources])
        with self.store.transaction():
            save_plan(self.store, plan)
        return get_job(self.store, job['id'])

    def dispatch(self, job):
        def forbidden_client(db_path):
            self.clients.append(db_path)
            raise AssertionError('Discovery must not be repeated in path phase')
        return _dispatch(self.store, get_job(self.store, job['id']), forbidden_client, lambda _: None)

    def test_discovery_queues_twenty_page_checks_for_its_own_provenance_only(self):
        url = 'https://own.example/'
        source, site_id = self.site(url)
        _outside, outside_id = self.site('https://outside.example/')
        job = self.ready_campaign([source])
        before = self.store.api_totals(), self.store.rows('SELECT * FROM claims')
        observations = self.store.one('SELECT COUNT(*) n FROM observations')['n']
        outcome = self.dispatch(job)
        self.assertEqual(outcome['state'], 'paused')
        self.assertEqual(outcome['path_sites'], 1)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], observations)
        current = get_job(self.store, job['id'])
        self.assertEqual(current['path_site_ids'], [site_id])
        self.assertNotIn(outside_id, current['path_site_ids'])
        campaign = current['path_campaigns'][0]['id']
        manifest = _load(self.store, campaign)
        self.assertEqual(manifest['pages_per_site'], 20)
        self.assertIsNone(manifest['groups'][0]['batch_id'])
        pages = {url: html_page(url, BODY + ''.join(f'<a href="/contact-{i}/">Contact {i}</a>' for i in range(30)), fetched_at=now())}
        pages.update({url + f'contact-{i}/': html_page(url + f'contact-{i}/', BODY, fetched_at=now()) for i in range(30)})
        collector = FakeCollector(pages)
        def execute(store, batch, **options):
            return run_path_check(store, batch, collector=collector, progress=lambda _: None)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=execute), \
                patch('wp_public_triage.anomaly_campaign.anomaly_campaign_report',
                      side_effect=AssertionError('The managed checkpoint publishes its own report')):
            outcome = self.dispatch(job)
        self.assertEqual(outcome['state'], 'complete')
        self.assertEqual(len(collector.calls), 20)
        manifest = _load(self.store, campaign)
        child = self.store.batch(manifest['groups'][0]['batch_id'])
        self.assertEqual(child['config']['pages_per_site'], 20)
        self.assertEqual(child['config']['max_gets'], 100)
        self.assertEqual(child['config']['max_seconds'], 500)
        self.assertEqual(child['config']['task_seconds'], 7)
        self.assertEqual(self.store.api_totals(), before[0])
        self.assertEqual(self.store.rows('SELECT * FROM claims'), before[1])
        batches = self.store.one('SELECT COUNT(*) n FROM batches')['n']
        self.assertEqual(self.dispatch(job)['state'], 'complete')
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM batches')['n'], batches)
        self.assertEqual(self.clients, [])

    def test_no_eligible_wordpress_finishes_without_check_or_outside_selection(self):
        source, _ = self.site('https://non-wp.example/', wordpress=False)
        self.site('https://outside.example/')
        job = self.ready_campaign([source])
        result = self.dispatch(job)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['path_sites'], 0)
        self.assertIn('Aucun WordPress', result['path_note'])
        self.assertEqual(get_job(self.store, job['id'])['path_campaigns'], [])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches WHERE source='path_check'")['n'], 0)
        self.assertEqual(self.clients, [])

    def test_reduced_ceiling_applies_only_when_child_is_first_created(self):
        url = 'https://own.example/'
        source, _ = self.site(url)
        job = self.ready_campaign([source])
        self.dispatch(job)
        campaign = get_job(self.store, job['id'])['path_campaigns'][0]['id']
        set_limits(self.store, {'max_pages_per_site': 7, 'max_gets_per_campaign': 11, 'max_seconds_per_campaign': 15})
        def interrupted(store, child, **options):
            with store.transaction():
                store.db.execute("UPDATE batches SET state='interrupted',elapsed_seconds=.5 WHERE id=?", (child,))
            raise KeyboardInterrupt()
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.dispatch(job)
        child = _load(self.store, campaign)['groups'][0]['batch_id']
        saved = self.store.batch(child)['config']
        self.assertEqual((saved['pages_per_site'], saved['max_gets'], saved['max_seconds']), (7, 11, 15))
        set_limits(self.store, {'max_pages_per_site': 2, 'max_gets_per_campaign': 1, 'max_seconds_per_campaign': 1})
        def resume(store, batch, **options):
            return run_path_check(store, batch, collector=FakeCollector({url: html_page(url, BODY, fetched_at=now())}), progress=lambda _: None)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=resume):
            self.assertEqual(self.dispatch(job)['state'], 'complete')
        self.assertEqual(_load(self.store, campaign)['groups'][0]['batch_id'], child)
        self.assertEqual(self.store.batch(child)['config'], saved)
        self.assertEqual(self.clients, [])

    def test_human_exclusion_between_phases_does_not_reintroduce_the_site(self):
        source, site_id = self.site('https://own.example/')
        job = self.ready_campaign([source])
        self.dispatch(job)
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (site_id,))['id']
        self.store.review(relation, 'rejected', 'Fixture exclusion')
        observations = self.store.one('SELECT COUNT(*) n FROM observations')['n']
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=AssertionError('Excluded site must not be collected')):
            self.assertEqual(self.dispatch(job)['state'], 'complete')
        current = get_job(self.store, job['id'])
        manifest = _load(self.store, current['path_campaigns'][0]['id'])
        self.assertEqual(manifest['excluded_site_ids'], [site_id])
        self.assertIsNone(manifest['groups'][0]['batch_id'])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], observations)
        self.assertEqual(self.store.one('SELECT decision FROM reviews WHERE relation_id=?', (relation,))['decision'], 'rejected')

    def test_business_targets_are_scoped_and_human_rejection_is_preserved(self):
        urls = ['https://business-a.example/', 'https://business-b.example/']
        with self.store.transaction():
            source = self.store.create_batch(business_configuration(), source='business')
        run_business(self.store, source, client=BusinessClient(items=[{'url': url, 'title': 'Plombier Lyon', 'rank': i + 1} for i, url in enumerate(urls)]),
                     collector=FakeCollector({url: html_page(url, BODY, fetched_at=now()) for url in urls}), progress=lambda _: None)
        rejected = self.store.one('SELECT id FROM business_targets WHERE batch_id=? ORDER BY id DESC LIMIT 1', (source,))['id']
        review_business(self.store, rejected, 'rejected', 'Fixture rejected target')
        eligible = self.store.one('SELECT site_id FROM business_targets WHERE batch_id=? ORDER BY id LIMIT 1', (source,))['site_id']
        self.site('https://outside.example/')
        job = self.ready_campaign([source], channel='business')
        totals = self.store.api_totals()
        self.assertEqual(self.dispatch(job)['state'], 'paused')
        self.assertEqual(get_job(self.store, job['id'])['path_site_ids'], [eligible])
        self.assertEqual(self.store.api_totals(), totals)
        self.assertEqual(self.clients, [])

    def test_existing_task_keeps_an_active_shared_publication_owner(self):
        source_a, site_a = self.site('https://a.example/')
        source_b, site_b = self.site('https://b.example/')
        job = self.ready_campaign([source_a, source_b])
        self.dispatch(job)
        current = get_job(self.store, job['id'])
        campaign = current['path_campaigns'][0]['id']
        _prepare_campaign_path_child(self.store, current, campaign)
        child = _load(self.store, campaign)['groups'][0]['batch_id']
        task = self.store.one('SELECT * FROM tasks WHERE batch_id=? ORDER BY id LIMIT 1', (child,))
        with self.store.transaction():
            self.store.enqueue(child, task['agency_id'], task['url'], task['kind'],
                               evidence={'kind': 'shared_known_site', 'site_id': site_b})
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (site_a,))['id']
        self.store.review(relation, 'rejected', 'One publication owner excluded')
        _prepare_campaign_path_child(self.store, current, campaign)
        self.assertEqual(self.store.one('SELECT state FROM tasks WHERE id=?', (task['id'],))['state'], 'pending')

    def test_recovery_does_not_queue_new_visits_after_human_exclusion(self):
        url = 'https://own.example/'
        source, site_id = self.site(url)
        job = self.ready_campaign([source])
        self.dispatch(job)
        current = get_job(self.store, job['id'])
        campaign = current['path_campaigns'][0]['id']
        _prepare_campaign_path_child(self.store, current, campaign)
        child = _load(self.store, campaign)['groups'][0]['batch_id']
        root = self.store.one('SELECT * FROM tasks WHERE batch_id=? ORDER BY id LIMIT 1', (child,))
        record_page(self.store, root, html_page(url, BODY + '<a href="/contact/">Contact</a>', fetched_at=now()))
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (site_id,))['id']
        self.store.review(relation, 'rejected', 'Excluded after root commit before analysis')
        collector = FakeCollector({})
        def resume(store, batch, **options):
            return run_path_check(store, batch, collector=collector, progress=lambda _: None)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=resume):
            self.assertEqual(self.dispatch(job)['state'], 'complete')
        self.assertEqual(collector.calls, [])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=? AND state='pending'", (child,))['n'], 0)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE batch_id=? AND url=?", (child, url + 'contact/'))['state'], 'skipped')

    def test_limited_discovery_remains_limited_after_successful_path_checks(self):
        url = 'https://own.example/'
        source, _ = self.site(url)
        job = self.ready_campaign([source])
        plan = plan_report(self.store, job['campaign_id'])
        plan['steps'][0]['state'] = 'limited'
        with self.store.transaction():
            save_plan(self.store, plan)
        self.assertEqual(self.dispatch(job)['state'], 'paused')
        def resume(store, batch, **options):
            return run_path_check(store, batch, collector=FakeCollector({url: html_page(url, BODY, fetched_at=now())}), progress=lambda _: None)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=resume):
            result = self.dispatch(job)
        self.assertEqual(result['state'], 'limited')
        self.assertTrue(result['discovery_limited'])

    def test_ten_site_group_stops_at_shared_get_budget_without_false_completion(self):
        sources = [self.site(f'https://own-{index}.example/')[0] for index in range(10)]
        job = self.ready_campaign(sources, max_gets=1)
        self.assertEqual(self.dispatch(job)['state'], 'paused')
        calls = []
        def collect(url, *, before_request, **options):
            calls.append(url)
            before_request(url)
            return html_page(url, BODY + '<a href="/contact/">Contact</a>', fetched_at=now())
        def resume(store, batch, **options):
            return run_path_check(store, batch, collector=collect, progress=lambda _: None)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=resume):
            result = self.dispatch(job)
        self.assertEqual(result['state'], 'limited')
        campaign = get_job(self.store, job['id'])['path_campaigns'][0]['id']
        manifest = _load(self.store, campaign)
        self.assertEqual(manifest['groups'][0]['state'], 'limited')
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM http_calls')['n'], 1)
        self.assertGreater(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=? AND state='pending'", (manifest['groups'][0]['batch_id'],))['n'], 0)


if __name__ == '__main__':
    unittest.main()
