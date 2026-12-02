"""Published-link second passes preserve source scope and committed quotas."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import wordpress_anomaly_report
from wp_public_triage.path_expansion import (create_path_expansion, expansion_candidates,
                                            path_expansion_report, run_path_expansion)
from wp_public_triage.paths import create_path_check, run_path_check
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


URL = 'https://client.example/'
BODY = '<meta name="generator" content="WordPress 6.8"><h1>Client de fixture</h1><p>Services et accompagnement des entreprises et particuliers.</p>'
LINKS = '<a href="/services/">Services</a><a href="/devis/">Devis</a><a href="/contact/">Contact</a><a href="/autre/">Autre page</a>'


class PathExpansionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'triage.sqlite3')
        self.parent, self.sid = additional_parent(self.store, URL)
        self.network = patch('socket.create_connection', side_effect=AssertionError('Fixture cannot access network'))
        self.network.start()
        self.source = self.first_pass()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def first_pass(self, body=BODY + LINKS, **changes):
        child = create_path_check(self.store, 'all', [self.sid], pages_per_site=1)
        run_path_check(self.store, child, collector=FakeCollector({URL: html_page(URL, body, **{'fetched_at': now(), **changes})}), progress=lambda _: None)
        return child

    def observation(self, url, *, date=None, status=200, kind='client'):
        batch = self.store.create_batch(configuration(), source='import')
        agency = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (self.parent,))['agency_id']
        with self.store.transaction():
            tid = self.store.enqueue(batch, agency, url, kind)
        return record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (tid,)),
                           html_page(url, BODY, status=status, fetched_at=date or now()))

    def additional_site(self, url, links):
        _, sid = additional_parent(self.store, url)
        batch = create_path_check(self.store, 'all', [sid], pages_per_site=1)
        run_path_check(self.store, batch, collector=FakeCollector({url: html_page(url, BODY + links, fetched_at=now())}), progress=lambda _: None)
        return sid

    def test_plan_is_readonly_ranked_and_never_repeats_roots(self):
        before = list(self.store.db.iterdump())
        with Store(self.store.path, readonly=True) as reader:
            plan = expansion_candidates(reader, owner='hunt-1')
        self.assertEqual(plan['summary'], {'remaining_sites': 1, 'remaining_urls': 4, 'selected_sites': 1, 'selected_urls': 2})
        self.assertEqual([c['url'] for c in plan['sites'][0]['candidates']], [URL + 'contact/', URL + 'devis/'])
        self.assertEqual(plan['network_calls'], 0)
        self.assertEqual(before, list(self.store.db.iterdump()))

    def test_twenty_published_seeds_keep_fixed_depth_and_original_first_pass(self):
        first = self.first_pass(BODY + ''.join(f'<a href="/service-{i}/">Service {i}</a>' for i in range(30)))
        before = self.store.batch(first)
        plan = expansion_candidates(self.store, owner='deep', limit=1, pages_per_site=20)
        self.assertEqual(plan['summary']['selected_urls'], 20)
        child = create_path_expansion(self.store, owner='deep', limit=1, pages_per_site=20)
        pages = {item['url']: html_page(item['url'], BODY, fetched_at=now())
                 for site in plan['sites'] for item in site['candidates']}
        report = run_path_expansion(self.store, child, collector=FakeCollector(pages), progress=lambda _: None)
        self.assertEqual(report['state'], 'complete')
        self.assertEqual(report['summary']['observed_pages'], 20)
        self.assertEqual(report['limits']['pages_per_site'], 20)
        self.assertEqual(report['limits']['max_depth'], 2)
        self.assertEqual(report['limits']['max_gets'], 200)
        self.assertEqual(self.store.batch(first), before)
        for value in (0, 21, True, 20.0, '20', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                expansion_candidates(self.store, pages_per_site=value)

    def test_never_expanded_site_precedes_repeat_even_with_lower_local_url_rank(self):
        child = create_path_expansion(self.store, owner='fair', limit=1, pages_per_site=1)
        before = self.store.batch(child)
        fresh = self.additional_site('https://z-new-client.example/', '<a href="/autre/">Autre page</a>')
        plan = expansion_candidates(self.store, owner='fair', limit=1, pages_per_site=5)
        self.assertEqual(plan['sites'][0]['site_id'], fresh)
        self.assertEqual([c['url'] for c in plan['sites'][0]['candidates']], ['https://z-new-client.example/autre/'])
        # Scheduling breadth changes only the next child. The committed pending
        # child is returned unchanged even while a fresh site ranks ahead.
        self.assertEqual(create_path_expansion(self.store, owner='fair', limit=1), child)
        self.assertEqual(self.store.batch(child), before)

    def test_pending_limited_blocked_and_skipped_destinations_still_count_as_coverage(self):
        child = create_path_expansion(self.store, owner='fair', limit=1, pages_per_site=1)
        fresh = self.additional_site('https://z-new-client.example/', '<a href="/autre/">Autre page</a>')
        for state in ('pending', 'running', 'blocked', 'skipped', 'done', 'partial'):
            with self.subTest(state=state):
                with self.store.transaction():
                    self.store.db.execute("UPDATE batches SET state='limited' WHERE id=?", (child,))
                    self.store.db.execute('UPDATE tasks SET state=? WHERE batch_id=?', (state, child))
                plan = expansion_candidates(self.store, owner='fair', limit=1)
                self.assertEqual(plan['sites'][0]['site_id'], fresh)

    def test_coverage_combines_committed_urls_across_proven_canonical_aliases(self):
        www = 'https://www.client.example/'
        alias_id = self.additional_site(www, LINKS)
        child = create_path_expansion(self.store, owner='fair', limit=1, pages_per_site=1,
            inventory={'sites': [], 'eligible_wordpress_site_ids': [alias_id]})
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='limited' WHERE id=?", (child,))
        # The committed destination belongs to www; a later received permanent
        # root alias now proves that the bare identity has the same coverage.
        self.first_pass(final_url=www, redirects=[{'url': URL, 'destination': www, 'status': 301}])
        fresh = self.additional_site('https://z-new-client.example/', '<a href="/autre/">Autre page</a>')
        plan = expansion_candidates(self.store, owner='fair', limit=1)
        self.assertEqual(plan['sites'][0]['site_id'], fresh)

    def test_end_to_end_new_child_preserves_old_quota_and_source_proof(self):
        old = self.store.batch(self.source)
        child = create_path_expansion(self.store, owner='hunt-1')
        config = self.store.batch(child)['config']
        self.assertEqual((config['max_gets'], config['max_seconds'], config['task_seconds']), (200, 600, 20))
        self.assertEqual(self.store.batch(self.source), old)
        collector = FakeCollector({URL + 'contact/': html_page(URL + 'contact/', BODY, status=500, fetched_at=now()),
            URL + 'devis/': html_page(URL + 'devis/', BODY + '<a href="/unplanned/">Autre</a>', fetched_at=now())})
        result = run_path_expansion(self.store, child, collector=collector, progress=lambda _: None)
        self.assertEqual(set(collector.calls), {URL + 'contact/', URL + 'devis/'})
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['summary']['observed_pages'], 2)
        self.assertEqual(self.store.batch(self.source), old)
        proof = next(p for p in result['pages'] if p['status'] == 500)['edges'][0]['evidence']
        self.assertEqual(proof['kind'], 'published_internal_link')
        self.assertEqual(proof['source_url'], URL)
        self.assertEqual(proof['source_sha256'], 'fixture')
        self.assertTrue(proof['source_observation_id'])
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 1)
        # Qualified sites leave the next-pass backlog, not just the requested URL.
        self.assertEqual(expansion_candidates(self.store, owner='hunt-1')['summary']['remaining_sites'], 0)

    def test_resume_reuses_child_tasks_and_original_limits_across_reopen(self):
        child = create_path_expansion(self.store, owner='hunt-1')
        self.assertEqual(create_path_expansion(self.store, owner='hunt-1'), child)
        collector = FakeCollector({URL + 'contact/': html_page(URL + 'contact/', BODY, fetched_at=now()),
            URL + 'devis/': html_page(URL + 'devis/', BODY, fetched_at=now())})
        run_path_expansion(self.store, child, collector=collector, progress=lambda _: None, stop_after=1)
        original = self.store.batch(child)['config']
        self.store.close()
        self.store = Store(self.root / 'triage.sqlite3')
        self.assertEqual(create_path_expansion(self.store, owner='hunt-1'), child)
        run_path_expansion(self.store, child, collector=collector, progress=lambda _: None)
        self.assertEqual(self.store.batch(child)['config'], original)
        self.assertEqual(len(collector.calls), 2)
        before = self.store.rows('SELECT * FROM observations')
        run_path_expansion(self.store, child, collector=FakeCollector({}), progress=lambda _: None)
        self.assertEqual(self.store.rows('SELECT * FROM observations'), before)

    def test_limited_child_does_not_gain_replacement_tasks_or_quota(self):
        child = create_path_expansion(self.store, owner='hunt-1')
        before = self.store.rows('SELECT * FROM tasks WHERE batch_id=?', (child,))
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='limited' WHERE id=?", (child,))
        second = create_path_expansion(self.store, owner='hunt-1')
        self.assertNotEqual(second, child)
        self.assertEqual(before, self.store.rows('SELECT * FROM tasks WHERE batch_id=?', (child,)))
        self.assertEqual({r['url'] for r in self.store.rows('SELECT url FROM tasks WHERE batch_id=?', (second,))}, {URL + 'autre/', URL + 'services/'})
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='limited' WHERE id=?", (second,))
        with self.assertRaisesRegex(ValueError, 'Aucune URL'):
            create_path_expansion(self.store, owner='hunt-1')

    def test_expansion_responses_do_not_start_an_unbounded_recursive_crawl(self):
        child = create_path_expansion(self.store, owner='hunt-1', pages_per_site=1)
        collector = FakeCollector({URL + 'contact/': html_page(URL + 'contact/', BODY + '<a href="/unplanned-deep/">Nouvelle page</a>', fetched_at=now())})
        run_path_expansion(self.store, child, collector=collector, progress=lambda _: None)
        plan = expansion_candidates(self.store, owner='hunt-1', pages_per_site=5)
        self.assertEqual({c['url'] for site in plan['sites'] for c in site['candidates']},
                         {URL + 'devis/', URL + 'services/', URL + 'autre/'})

    def test_recent_refusals_observations_and_pending_urls_are_skipped(self):
        self.observation(URL + 'contact/', status=403)
        self.observation(URL + 'devis/')
        agency = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (self.parent,))['agency_id']
        batch = self.store.create_batch(configuration(), source='import')
        with self.store.transaction():
            self.store.enqueue(batch, agency, URL + 'services/', 'client')
        plan = expansion_candidates(self.store)
        self.assertEqual([c['url'] for c in plan['sites'][0]['candidates']], [URL + 'autre/'])

    def test_old_completed_refusal_can_be_revisited_after_48_hours(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.observation(URL + 'contact/', status=403, date=old)
        plan = expansion_candidates(self.store)
        self.assertIn(URL + 'contact/', [c['url'] for c in plan['sites'][0]['candidates']])

    def test_refusal_with_unknown_date_is_not_permission_to_try_again(self):
        oid = self.observation(URL + 'contact/', status=403)
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET observed_at='unknown' WHERE id=?", (oid,))
        plan = expansion_candidates(self.store, pages_per_site=5)
        self.assertNotIn(URL + 'contact/', [c['url'] for c in plan['sites'][0]['candidates']])

    def test_newer_source_refusal_invalidates_old_links(self):
        self.observation(URL, status=403)
        self.assertEqual(expansion_candidates(self.store)['sites'], [])

    def test_link_facts_must_match_original_source_date_and_fingerprint(self):
        row = self.store.one('SELECT a.id,a.result_json FROM path_analyses a JOIN observations o ON o.id=a.observation_id JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?', (self.source,))
        result = json.loads(row['result_json'])
        for link in result['links']['links']:
            link['source_sha256'] = 'different-source'
        with self.store.transaction():
            self.store.db.execute('UPDATE path_analyses SET result_json=? WHERE id=?', (dumps(result), row['id']))
        self.assertEqual(expansion_candidates(self.store)['sites'], [])

    def test_stale_unhashed_partial_and_private_sources_do_not_seed(self):
        self.first_pass('<h1>Fixture sans marqueur CMS</h1><a href="/login">Connexion</a><a href="/cdn-cgi/l/email-protection">Mail</a>')
        self.assertEqual(expansion_candidates(self.store)['sites'], [])
        for changes in ({'sha256': None}, {'truncated': True}):
            with self.subTest(changes=changes):
                self.first_pass(**changes)
                self.assertEqual(expansion_candidates(self.store)['sites'], [])
        old = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.first_pass(fetched_at=old)
        self.assertEqual(expansion_candidates(self.store)['sites'], [])

    def test_proven_root_alias_is_retained_without_www_scope_guessing(self):
        www = 'https://www.client.example/'
        self.first_pass(final_url=www, redirects=[{'url': URL, 'destination': www, 'status': 301}])
        child = create_path_expansion(self.store)
        report = path_expansion_report(self.store, child)
        for page in report['pages']:
            self.assertTrue(page['url'].startswith(www))
            proof = page['edges'][0]['evidence']
            self.assertIsNotNone(proof.get('scope_alias_observation_id'))
        self.first_pass(final_url=www, redirects=[{'url': URL, 'destination': www, 'status': 302}])
        self.assertEqual(expansion_candidates(self.store, owner='different')['sites'], [])

    def test_qualified_or_noneligible_sites_cannot_enter_second_pass(self):
        for inventory in ({'sites': [], 'eligible_wordpress_site_ids': []},
                          {'sites': [{'site_ids': [self.sid]}], 'eligible_wordpress_site_ids': [self.sid]}):
            with self.subTest(inventory=inventory):
                self.assertEqual(expansion_candidates(self.store, inventory=inventory)['sites'], [])


if __name__ == '__main__':
    unittest.main()
