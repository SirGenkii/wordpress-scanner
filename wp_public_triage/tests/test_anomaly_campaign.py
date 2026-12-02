"""Campaign checkpoints and conservative, evidence-based target counting."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import (
    _create_campaign_from_inventory, anomaly_campaign_report, create_anomaly_campaign, run_anomaly_campaign,
    wordpress_anomaly_report,
)
from wp_public_triage.front import analyze_front_batch
from wp_public_triage.paths import create_path_check, run_path_check
from wp_public_triage.pipeline import record_page
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


BODY = '<meta name="generator" content="WordPress 6.8"><h1>Entreprise de fixture</h1><p>Interventions, entretien et dépannage pour les particuliers et professionnels.</p>'


class AnomalyCampaignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'corpus.sqlite3')
        self.socket = patch('socket.create_connection', side_effect=AssertionError('No network in campaign fixtures'))
        self.socket.start()

    def tearDown(self):
        self.socket.stop()
        self.store.close()
        self.temp.cleanup()

    def site(self, url='https://client.example/'):
        parent, site_id = additional_parent(self.store, url)
        row = self.store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client'", (parent,))
        with self.store.transaction():
            self.store.db.execute('UPDATE observations SET observed_at=?,page_json=? WHERE id=?', (now(), dumps(html_page(url, BODY, fetched_at=now())), row['id']))
        qualify_batch(self.store, parent)
        analyze_front_batch(self.store, parent)
        return parent, site_id

    def observe(self, parent, url, body='', status=200, fetched_at=None, **extra):
        agency_id = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (parent,))['agency_id']
        # A separate refresh batch represents an actual later observation.
        config = self.store.batch(parent)['config']
        batch = self.store.create_batch(config, source='refresh')
        with self.store.transaction():
            task = self.store.enqueue(batch, agency_id, url, 'client')
        observation_id = record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)), html_page(url, body, status=status, fetched_at=fetched_at or now(), **extra))
        qualify_batch(self.store, batch)
        analyze_front_batch(self.store, batch)
        return observation_id

    def test_latest_published_404_counts_with_wordpress_proof_and_exact_link_source(self):
        parent, site_id = self.site()
        batch = create_path_check(self.store, 'all', [site_id])
        pages = {'https://client.example/': html_page('https://client.example/', BODY + '<a href="/service/">Service</a>', fetched_at=now()),
                 'https://client.example/service/': html_page('https://client.example/service/', '<h1>404</h1>', status=404, fetched_at=now())}
        run_path_check(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 1)
        dossier = report['sites'][0]
        self.assertEqual(dossier['site_ids'], [site_id])
        self.assertEqual(dossier['wordpress'][0]['state'], 'current_detected')
        signal = dossier['signals'][0]
        self.assertEqual(signal['url'], 'https://client.example/service/')
        self.assertEqual(signal['link_proofs'][0]['evidence']['anchor'], 'Service')
        self.assertTrue(dossier['wordpress'][0]['proof']['evidence'])

    def test_freshness_ages_out_without_erasing_historical_check_or_constat(self):
        parent, site_id = self.site()
        other_parent, unchecked_site = self.site('https://unchecked.example/')
        batch = create_path_check(self.store, 'all', [site_id])
        date = datetime.now(timezone.utc).replace(microsecond=0)
        pages = {'https://client.example/': html_page('https://client.example/', BODY + '<a href="/service/">Service</a>', fetched_at=date.isoformat()),
                 'https://client.example/service/': html_page('https://client.example/service/', '<h1>404</h1>', status=404, fetched_at=date.isoformat())}
        run_path_check(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)
        fresh = wordpress_anomaly_report(self.store, as_of=date + timedelta(seconds=1))
        self.assertEqual(fresh['summary']['checked_wordpress_sites'], 1)
        self.assertEqual(fresh['summary']['checked_wordpress_sites_total'], 1)
        self.assertEqual(fresh['summary']['checked_wordpress_sites_stale'], 0)
        self.assertEqual(fresh['summary']['never_checked_wordpress_sites'], 1)
        self.assertEqual(fresh['summary']['count'], 1)
        self.assertEqual(fresh['summary']['stale_anomaly_sites'], 0)
        future = date + timedelta(hours=49)
        old = wordpress_anomaly_report(self.store, as_of=future)
        self.assertEqual(old['summary']['checked_wordpress_sites'], 0)
        self.assertEqual(old['summary']['checked_wordpress_sites_total'], 1)
        self.assertEqual(old['summary']['checked_wordpress_sites_stale'], 1)
        self.assertEqual(old['summary']['never_checked_wordpress_sites'], 1)
        self.assertEqual(old['summary']['max_age_hours'], 48)
        self.assertEqual(old['summary']['count'], 0)
        self.assertEqual(old['summary']['stale_anomaly_sites'], 1)
        self.assertEqual(old['sites'], [])
        self.assertEqual(old['excluded'], [])
        self.assertEqual(set(old['unchecked_wordpress_site_ids']), {site_id, unchecked_site})
        # A later successful observation of the exact URL supersedes the old
        # error for both the strict current report and the aggregate old count.
        self.observe(parent, 'https://client.example/service/', BODY,
                     fetched_at=(date + timedelta(hours=48, minutes=1)).isoformat())
        updated = wordpress_anomaly_report(self.store, as_of=future)
        self.assertEqual(updated['summary']['count'], 0)
        self.assertEqual(updated['summary']['stale_anomaly_sites'], 0)
        self.assertEqual(updated['summary']['checked_wordpress_sites_total'], 1)

    def test_old_agency_reference_404_alone_is_excluded(self):
        parent, site_id = self.site()
        self.observe(parent, 'https://client.example/ancienne-reference/', status=404)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertIn('unpublished_or_stale_reference_error', [row['reason'] for row in report['excluded']])
        self.assertEqual(report['eligible_wordpress_site_ids'], [site_id])
        old = wordpress_anomaly_report(self.store, as_of=datetime.now(timezone.utc) + timedelta(hours=49))
        self.assertEqual(old['summary']['stale_anomaly_sites'], 0)
        self.assertEqual(old['sites'], [])
        self.assertEqual(old['excluded'], [])

    def test_technical_helper_errors_are_excluded_from_historical_results(self):
        parent, site_id = self.site()
        self.observe(parent, 'https://client.example/cdn-cgi/l/email-protection', status=500)
        self.observe(parent, 'https://client.example/login', status=404)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertIn('technical_utility_not_document', [row['reason'] for row in report['excluded']])
        self.assertEqual(sum(row['reason'] == 'technical_utility_not_document' for row in report['excluded']), 2)

    def test_historical_wordpress_and_root_error_count_but_new_200_clears_same_url(self):
        parent, site_id = self.site()
        # Microseconds avoid dependence on wall clock second boundaries.
        first = datetime.now(timezone.utc)
        self.observe(parent, 'https://client.example/', status=500, fetched_at=first.isoformat())
        report = wordpress_anomaly_report(self.store, as_of=first + timedelta(seconds=1))
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['sites'][0]['wordpress'][0]['state'], 'historical_detected')
        self.observe(parent, 'https://client.example/', BODY, fetched_at=(first + timedelta(milliseconds=1)).isoformat())
        self.assertEqual(wordpress_anomaly_report(self.store, as_of=first + timedelta(seconds=1))['summary']['count'], 0)

    def test_refusals_transport_errors_and_old_anomalies_do_not_count(self):
        parent, site_id = self.site()
        self.observe(parent, 'https://client.example/', status=403)
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)
        self.observe(parent, 'https://client.example/', status=None, error='DNS timeout')
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)
        past = datetime.now(timezone.utc) - timedelta(hours=49)
        self.observe(parent, 'https://client.example/', status=500, fetched_at=past.isoformat())
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)

    def test_probable_wordpress_is_separate_from_target(self):
        parent, site_id = self.site()
        with self.store.transaction():
            for row in self.store.rows('SELECT id,result_json FROM technical_analyses'):
                result = json.loads(row['result_json'])
                result['cms']['state'] = 'probable'
                self.store.db.execute('UPDATE technical_analyses SET result_json=? WHERE id=?', (dumps(result), row['id']))
        self.observe(parent, 'https://client.example/', status=500)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertEqual(report['summary']['probable_wordpress_sites'], 1)
        self.assertNotIn(site_id, report['eligible_wordpress_site_ids'])

    def test_previous_analyzer_history_preserves_cms_after_version_change(self):
        parent, site_id = self.site()
        self.observe(parent, 'https://client.example/', status=500)
        with patch('wp_public_triage.qualification.ANALYZER_VERSION', 'tech-not-yet-run'):
            report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['sites'][0]['wordpress'][0]['state'], 'historical_detected')
        self.assertTrue(report['sites'][0]['wordpress'][0]['proof']['analyzer_version'])

    def test_current_non_wordpress_detection_does_not_count_an_old_wordpress_history(self):
        parent, site_id = self.site()
        self.observe(parent, 'https://client.example/', '<meta name="generator" content="Drupal 10"><h1>Migration</h1>')
        self.observe(parent, 'https://client.example/service/', status=500)
        report = wordpress_anomaly_report(self.store)
        self.assertNotIn(site_id, report['eligible_wordpress_site_ids'])
        self.assertEqual(report['summary']['count'], 0)

    def test_current_blocked_technical_observation_cannot_borrow_old_front_error(self):
        parent, site_id = self.site()
        obs = self.observe(parent, 'https://client.example/', status=500)
        with self.store.transaction():
            row = self.store.one('SELECT id,result_json FROM technical_analyses WHERE observation_id=? ORDER BY id DESC', (obs,))
            result = json.loads(row['result_json'])
            result['public_state'].update(state='blocked', reason='challenge', coverage='none')
            self.store.db.execute('UPDATE technical_analyses SET result_json=? WHERE id=?', (dumps(result), row['id']))
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)

    def test_missing_source_hash_cannot_manufacture_a_current_published_404(self):
        parent, site_id = self.site()
        batch = create_path_check(self.store, 'all', [site_id])
        pages = {'https://client.example/': html_page('https://client.example/', BODY + '<a href="/service/">Service</a>', fetched_at=now()),
                 'https://client.example/service/': html_page('https://client.example/service/', '', status=404, fetched_at=now())}
        run_path_check(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 1)
        with self.store.transaction():
            for edge in self.store.rows('SELECT id,evidence_json FROM task_edges'):
                evidence = json.loads(edge['evidence_json'])
                if evidence.get('kind') == 'published_internal_link':
                    evidence['source_sha256'] = 'not-the-observed-source'
                    self.store.db.execute('UPDATE task_edges SET evidence_json=? WHERE id=?', (dumps(evidence), edge['id']))
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertIn('unpublished_or_stale_reference_error', [row['reason'] for row in report['excluded']])

    def test_same_second_conflicting_browser_and_html_do_not_use_unrelated_ids_as_time(self):
        from wp_public_triage.browsing import create_browser_check, run_browser_check
        from wp_public_triage.tests.test_browsing import capture
        parent, site_id = self.site()
        date = now()
        self.observe(parent, 'https://client.example/', status=500, fetched_at=date)
        # The HTML observation ID is intentionally larger than the first browser
        # ID. Their namespaces cannot resolve which response occurred later.
        batch = create_browser_check(self.store, 'all', [site_id])
        run_browser_check(self.store, batch, renderer=lambda url, **kwargs: capture(url, observed_at=date), progress=lambda _: None)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertIn(site_id, report['eligible_wordpress_site_ids'])
        self.assertIn('conflicting_channels_at_same_time', [row['reason'] for row in report['excluded']])

    def test_browser_http404_on_old_unpublished_reference_does_not_count(self):
        from wp_public_triage.browsing import create_browser_check, run_browser_check
        from wp_public_triage.tests.test_browsing import capture
        parent, site_id = self.site()
        old = 'https://client.example/ancienne-reference/'
        self.observe(parent, old, status=404)
        date = now()
        event = {'url': old, 'method': 'GET', 'resource_type': 'document', 'is_main_frame': True,
                 'status': 404, 'decision': 'fetched', 'observed_at': date}
        batch = create_browser_check(self.store, 'all', [site_id])
        run_browser_check(self.store, batch, renderer=lambda url, **kwargs: capture(url, observed_at=date, resources=[event]), progress=lambda _: None)
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 0)
        self.assertIn('unpublished_or_stale_reference_error', [row['reason'] for row in report['excluded']])

    def test_proved_permanent_root_alias_is_counted_once(self):
        parent, first = self.site('https://client.example/')
        other_parent, second = self.site('https://www.client.example/')
        observation_id = self.observe(parent, 'https://client.example/', status=500)
        self.observe(other_parent, 'https://www.client.example/', status=500)
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 2)
        with self.store.transaction():
            self.store.db.execute('INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)', (first, observation_id, 'https://www.client.example/', 'https://client.example/', 301))
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(set(report['sites'][0]['site_ids']), {first, second})
        self.assertEqual(report['summary']['eligible_wordpress_sites'], 1)

    def test_historical_counts_merge_proved_aliases_without_double_counting_current_constats(self):
        parent, first = self.site('https://client.example/')
        other_parent, second = self.site('https://www.client.example/')
        date = datetime.now(timezone.utc).replace(microsecond=0)
        for site_id, url in ((first, 'https://client.example/'), (second, 'https://www.client.example/')):
            batch = create_path_check(self.store, 'all', [site_id], pages_per_site=1)
            run_path_check(self.store, batch, collector=FakeCollector({
                url: html_page(url, '', status=500, fetched_at=date.isoformat()),
            }), progress=lambda _: None)
        future = date + timedelta(hours=49)
        before = wordpress_anomaly_report(self.store, as_of=future)
        self.assertEqual(before['summary']['checked_wordpress_sites_total'], 2)
        self.assertEqual(before['summary']['stale_anomaly_sites'], 2)
        observation_id = self.store.one("SELECT id FROM observations ORDER BY id LIMIT 1")['id']
        with self.store.transaction():
            self.store.db.execute('INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)',
                                  (first, observation_id, 'https://www.client.example/', 'https://client.example/', 301))
        after = wordpress_anomaly_report(self.store, as_of=future)
        self.assertEqual(after['summary']['checked_wordpress_sites_total'], 1)
        self.assertEqual(after['summary']['checked_wordpress_sites_stale'], 1)
        self.assertEqual(after['summary']['stale_anomaly_sites'], 1)
        self.assertEqual(after['sites'], [])
        self.observe(parent, 'https://client.example/', status=500,
                     fetched_at=(future - timedelta(hours=1)).isoformat())
        mixed = wordpress_anomaly_report(self.store, as_of=future)
        self.assertEqual(mixed['summary']['count'], 1)
        self.assertEqual(mixed['summary']['stale_anomaly_sites'], 0)

    def test_historical_technical_helper_proof_cannot_add_to_stale_count(self):
        from wp_public_triage.link_policy import prepare_link_policy_assessments
        from wp_public_triage.tests.test_link_policy import HELPER, SCRIPT, TOKEN, URL
        parent, site_id = self.site(URL)
        date = datetime.now(timezone.utc).replace(microsecond=0)
        batch = create_path_check(self.store, 'all', [site_id], pages_per_site=2)
        pages = {URL: html_page(URL, BODY + HELPER + SCRIPT, fetched_at=date.isoformat()),
                 URL + TOKEN: html_page(URL + TOKEN, '', status=404, fetched_at=date.isoformat())}
        with patch('wp_public_triage.paths.is_protected_email_anchor', return_value=False):
            run_path_check(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)
        self.assertEqual(prepare_link_policy_assessments(self.store)['helper_links'], 1)
        report = wordpress_anomaly_report(self.store, as_of=date + timedelta(hours=49))
        self.assertEqual(report['summary']['stale_anomaly_sites'], 0)
        self.assertEqual(report['summary']['checked_wordpress_sites_total'], 1)
        self.assertEqual(report['sites'], [])
        self.assertEqual(report['excluded'], [])

    def test_temporary_or_nonroot_alias_does_not_merge_target_count(self):
        parent, first = self.site('https://client.example/')
        other_parent, second = self.site('https://www.client.example/')
        obs = self.observe(parent, 'https://client.example/', status=500)
        self.observe(other_parent, 'https://www.client.example/', status=500)
        for source, dest, status in [('https://www.client.example/', 'https://client.example/', 302),
                                     ('https://www.client.example/one/', 'https://client.example/two/', 301)]:
            with self.store.transaction():
                self.store.db.execute('INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)', (first, obs, source, dest, status))
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 2)

    def test_wordpress_proof_on_bare_identity_can_qualify_error_on_proved_www_alias(self):
        parent, first = self.site('https://client.example/')
        other_parent, second = additional_parent(self.store, 'https://www.client.example/')
        qualify_batch(self.store, other_parent)
        analyze_front_batch(self.store, other_parent)
        obs = self.observe(other_parent, 'https://www.client.example/', status=500)
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)
        with self.store.transaction():
            self.store.db.execute('INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)',
                                 (second, obs, 'https://www.client.example/', 'https://client.example/', 301))
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 1)
        proof = report['sites'][0]['wordpress'][0]
        self.assertEqual(proof['state'], 'alias_historical_detected')
        self.assertEqual(proof['proof_site_id'], first)
        self.assertEqual(proof['alias_proofs'][0]['status'], 301)

    def test_finite_plan_resume_reuses_children_and_finished_checks(self):
        site_ids, pages = [], {}
        for index in range(12):
            url = f'https://client-{index}.example/'
            parent, site_id = self.site(url)
            site_ids.append(site_id)
            pages[url] = html_page(url, BODY, fetched_at=now())
        campaign = create_anomaly_campaign(self.store, limit=12, pages_per_site=1)
        collector = FakeCollector(pages)
        result = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None, stop_after_batches=1)
        self.assertEqual(result['state'], 'paused')
        self.assertEqual(result['summary']['child_batches'], 1)
        self.assertEqual(len(collector.calls), 10)
        result = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(len(collector.calls), 12)
        child_ids = [group['batch_id'] for group in result['campaign']['groups']]
        observations = self.store.rows('SELECT * FROM observations')
        result = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None)
        self.assertEqual(child_ids, [group['batch_id'] for group in result['campaign']['groups']])
        self.assertEqual(observations, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(len(collector.calls), 12)
        self.assertEqual(result['campaign']['max_gets'], 400)
        self.assertEqual(result['campaign']['max_seconds'], 1200)
        self.assertEqual(wordpress_anomaly_report(self.store)['unchecked_wordpress_site_ids'], [])

    def test_child_commit_survives_interrupt_before_execution(self):
        parent, site_id = self.site()
        campaign = create_anomaly_campaign(self.store, [site_id], pages_per_site=1)
        with patch('wp_public_triage.anomaly_campaign.run_path_check', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                run_anomaly_campaign(self.store, campaign, progress=lambda _: None)
        interrupted = anomaly_campaign_report(self.store, campaign)
        self.assertEqual(interrupted['state'], 'interrupted')
        self.assertEqual(len(interrupted['children']), 1)
        child = interrupted['children'][0]['batch_id']
        collector = FakeCollector({'https://client.example/': html_page('https://client.example/', BODY, fetched_at=now())})
        result = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['children'][0]['batch_id'], child)
        self.assertEqual(collector.calls, ['https://client.example/'])

    def test_limited_child_is_not_replaced_or_given_a_new_quota_on_resume(self):
        from wp_public_triage.paths import create_path_check as create_child
        parent, site_id = self.site()
        campaign = create_anomaly_campaign(self.store, [site_id])
        def limited_child(*args, **kwargs):
            batch = create_child(*args, **kwargs)
            config = self.store.batch(batch)['config']
            config['max_gets'] = 1
            with self.store.transaction():
                self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
            return batch
        calls = []
        def collector(url, **kwargs):
            calls.append(url)
            reservation = kwargs['before_request']
            with self.store.transaction():
                self.store.db.execute('INSERT INTO http_calls(batch_id,task_id,url,reserved_at) VALUES (?,?,?,?)',
                                      (reservation.batch_id, reservation.task_id, url, now()))
            return html_page(url, BODY + '<a href="/service/">Service</a>', fetched_at=now())
        with patch('wp_public_triage.anomaly_campaign.create_path_check', side_effect=limited_child):
            first = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None)
        self.assertEqual(first['state'], 'limited')
        child_id = first['campaign']['groups'][0]['batch_id']
        second = run_anomaly_campaign(self.store, campaign, collector=collector, progress=lambda _: None)
        self.assertEqual(second['state'], 'limited')
        self.assertEqual(second['campaign']['groups'][0]['batch_id'], child_id)
        self.assertEqual(second['summary']['http_gets'], 1)
        self.assertEqual(calls, ['https://client.example/'])

    def test_read_only_report_and_invalid_selection(self):
        parent, site_id = self.site()
        for args in ({'limit': 101}, {'limit': True}, {'pages_per_site': 21}, {'pages_per_site': True}, {'site_ids': [999999]}, {'site_ids': []}):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    create_anomaly_campaign(self.store, **args)
        campaign = create_anomaly_campaign(self.store, [site_id], pages_per_site=1)
        with Store(self.store.path, readonly=True) as reader:
            report = anomaly_campaign_report(reader, campaign)
            self.assertEqual(report['state'], 'pending')
            self.assertEqual(report['summary']['child_batches'], 0)
            self.assertEqual(report['global']['summary']['count'], 0)

    def test_twenty_page_campaign_keeps_default_and_committed_child_budgets(self):
        _, site_id = self.site()
        ordinary = create_anomaly_campaign(self.store, [site_id])
        ordinary_before = anomaly_campaign_report(self.store, ordinary)['campaign']
        self.assertEqual(ordinary_before['pages_per_site'], 5)
        deep = create_anomaly_campaign(self.store, [site_id], pages_per_site=20)
        collector = FakeCollector({'https://client.example/': html_page('https://client.example/', BODY, fetched_at=now())})
        result = run_anomaly_campaign(self.store, deep, collector=collector, progress=lambda _: None)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['campaign']['pages_per_site'], 20)
        self.assertEqual(result['children'][0]['limits']['pages_per_site'], 20)
        self.assertEqual(result['campaign']['max_gets'], 200)
        self.assertEqual(result['campaign']['max_seconds'], 600)
        self.assertEqual(anomaly_campaign_report(self.store, ordinary)['campaign'], ordinary_before)

    def test_private_creation_reuses_internal_inventory_without_rebuilding_report(self):
        _, site_id = self.site()
        inventory = wordpress_anomaly_report(self.store)
        counts = {table: self.store.one('SELECT COUNT(*) n FROM ' + table)['n']
                  for table in ('batches', 'observations', 'http_calls', 'api_calls')}
        with patch('wp_public_triage.anomaly_campaign.wordpress_anomaly_report', side_effect=AssertionError('No duplicate inventory calculation')):
            campaign = _create_campaign_from_inventory(self.store, inventory, [site_id, site_id], pages_per_site=20)
            manifest = json.loads(self.store.one('SELECT value FROM metadata WHERE key=?', ('anomaly_campaign:' + campaign,))['value'])
            self.assertEqual(manifest['site_ids'], [site_id])
            self.assertEqual(manifest['pages_per_site'], 20)
            self.assertEqual(manifest['max_gets'], 200)
            self.assertEqual(manifest['max_seconds'], 600)
            for selected in ([999999], [True], [], ['1']):
                with self.subTest(selected=selected), self.assertRaises(ValueError):
                    _create_campaign_from_inventory(self.store, inventory, selected)
        for table, count in counts.items():
            self.assertEqual(self.store.one('SELECT COUNT(*) n FROM ' + table)['n'], count)

    def test_private_manifest_keeps_parent_transaction_atomic(self):
        _, site_id = self.site()
        inventory = wordpress_anomaly_report(self.store)
        with self.assertRaisesRegex(RuntimeError, 'parent interruption'):
            with self.store.transaction():
                campaign = _create_campaign_from_inventory(self.store, inventory, [site_id])
                raise RuntimeError('parent interruption')
        self.assertIsNone(self.store.one('SELECT value FROM metadata WHERE key=?', ('anomaly_campaign:' + campaign,)))

    def test_public_creation_validates_before_heavy_report_and_checks_fresh_eligibility(self):
        _, site_id = self.site()
        with patch('wp_public_triage.anomaly_campaign.wordpress_anomaly_report', side_effect=AssertionError('Invalid input must not rebuild inventory')):
            for options in ({'limit': 0}, {'pages_per_site': 21}, {'site_ids': [True]}, {'site_ids': '1'}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    create_anomaly_campaign(self.store, **options)
        with patch('wp_public_triage.anomaly_campaign.wordpress_anomaly_report', wraps=wordpress_anomaly_report) as fresh:
            with self.assertRaises(ValueError):
                create_anomaly_campaign(self.store, [999999])
            fresh.assert_called_once_with(self.store)
        with patch('wp_public_triage.anomaly_campaign.wordpress_anomaly_report', wraps=wordpress_anomaly_report) as fresh:
            campaign = create_anomaly_campaign(self.store, [site_id])
            fresh.assert_called_once_with(self.store)
        self.assertIsNotNone(self.store.one('SELECT value FROM metadata WHERE key=?', ('anomaly_campaign:' + campaign,)))


if __name__ == '__main__':
    unittest.main()
