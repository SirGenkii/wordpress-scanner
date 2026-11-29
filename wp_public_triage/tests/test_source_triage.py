"""Offline source findings keep publication, chronology and CMS proof separate."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import wordpress_anomaly_report
from wp_public_triage.front import analyze_front_batch
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.source_triage import (
    ANALYSIS_VERSION, analyze_cached_sources, export_source_triage,
    prepare_source_analyses, source_triage_report,
)
from wp_public_triage.storage import Store
from wp_public_triage.tests.test_pipeline import html_page
from wp_public_triage.tests.test_refresh import additional_parent


URL = 'https://agency.example/'
BODY = '<meta name="generator" content="WordPress 6.8"><h1>Agence de fixture</h1>'


class SourceTriageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'triage.sqlite3')
        self.clock = datetime.now(timezone.utc).replace(microsecond=0)
        with self.store.transaction():
            self.agency = self.store.agency(URL, 'Agence de fixture')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def add(self, path, text=BODY, *, age=10, kind='project', **changes):
        date = (self.clock - timedelta(seconds=age)).isoformat()
        batch = self.store.create_batch(configuration())
        with self.store.transaction():
            task = self.store.enqueue(batch, self.agency, URL + path, kind)
        page = html_page(URL + path, text, fetched_at=date, **changes)
        return record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)), page)

    def pair(self, **changes):
        source = self.add('', BODY + '<a href="/case/">Projet de fixture</a>', age=20, kind='agency')
        error = self.add('case/', status=500, **changes)
        return source, error

    def report(self):
        return analyze_cached_sources(self.store, as_of=self.clock)

    def test_real_parsers_group_errors_and_retain_dated_link_and_cms_proofs(self):
        source, error = self.pair()
        self.add('other/', text='', status=404)  # orphaned URL does not join the dossier
        result = self.report()
        self.assertEqual(result['summary']['origins_with_signals'], 1)
        case = result['sites'][0]
        self.assertEqual(len(case['signals']), 1)
        self.assertEqual(case['wordpress']['proof']['observation_id'], error)
        self.assertEqual(case['signals'][0]['link_proofs'][0]['source_observation_id'], source)
        self.assertEqual(case['signals'][0]['front']['findings'][0]['code'], 'http_server_error')
        self.assertEqual(result['network_calls'], 0)

    def test_latest_response_from_other_role_suppresses_old_error(self):
        self.pair()
        self.add('case/', BODY, age=0, kind='client')
        self.assertEqual(self.report()['sites'], [])

    def test_latest_refusal_does_not_borrow_previous_error(self):
        self.pair()
        self.add('case/', BODY, age=0, status=403)
        self.assertEqual(self.report()['sites'], [])

    def test_latest_source_without_link_cannot_borrow_old_publication(self):
        self.pair()
        self.add('', BODY, age=0, kind='agency')
        self.assertEqual(self.report()['sites'], [])

    def test_stale_expired_blocked_and_unhashed_sources_are_not_publications(self):
        for changes in ({'age': 49 * 3600}, {'raw_expired': True}, {'status': 403}, {'sha256': None}):
            with self.subTest(changes=changes):
                # Each newest source replaces the previous one even if unusable.
                self.add('', BODY + '<a href="/case/">Projet</a>', kind='agency', **changes)
                self.add('case/', status=404)
                self.assertEqual(self.report()['sites'], [])

    def test_cross_site_source_roles_and_private_routes_do_not_create_agency_cases(self):
        self.add('', BODY + '<a href="/login">Connexion</a>', kind='agency')
        self.add('login', status=404)
        for url in ['https://client.example/', 'https://client.example/case/']:
            self.add('foreign-' + str(len(url)), BODY + '<a href="/case/">Projet</a>',
                     final_url=url, status=500 if url.endswith('/case/') else 200)
        self.assertEqual(self.report()['sites'], [])

    def test_probable_wordpress_and_newer_other_cms_do_not_qualify(self):
        self.add('', '<title>WordPress</title><a href="/case/">Projet</a>', kind='agency')
        self.add('case/', '<title>WordPress</title>', status=500)
        self.assertEqual(self.report()['sites'], [])
        self.pair()
        self.add('', '<meta name="generator" content="Drupal"><a href="/case/">Projet</a>', age=0, kind='agency')
        self.assertEqual(self.report()['sites'], [])

    def test_readonly_export_escapes_content_without_mutation_or_network(self):
        self.pair()
        before = list(self.store.db.iterdump())
        with Store(self.store.path, readonly=True) as reader:
            with patch('socket.create_connection', side_effect=AssertionError('No network')):
                report = analyze_cached_sources(reader, as_of=self.clock)
                report['sites'][0]['signals'][0]['link_proofs'][0]['anchor'] = '<img src=x onerror=alert(1)>'
                report['sites'][0]['signals'][0]['link_proofs'].append({
                    **report['sites'][0]['signals'][0]['link_proofs'][0], 'anchor': 'Seconde preuve'})
                result = export_source_triage(report, self.root / 'export')
        html = (self.root / 'export/index.html').read_text()
        self.assertNotIn('<img', html)
        self.assertIn('&lt;img', html)
        self.assertIn('aucune relation cliente créée', html)
        self.assertIn('<details><summary>Autres preuves de publication (1)', html)
        self.assertIn('Seconde preuve', html)
        self.assertEqual(json.loads((self.root / 'export/source-anomalies.json').read_text()), report)
        self.assertEqual(result['network_calls'], 0)
        self.assertEqual(before, list(self.store.db.iterdump()))

    def test_preparation_is_incremental_versioned_and_preserves_observation_dates(self):
        self.pair()
        before = self.store.rows('SELECT * FROM observations')
        self.assertEqual(prepare_source_analyses(self.store)['analyses_created'], 2)
        stored = self.store.rows('SELECT * FROM source_analyses')
        self.assertEqual(prepare_source_analyses(self.store)['analyses_created'], 0)
        self.assertEqual(stored, self.store.rows('SELECT * FROM source_analyses'))
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))
        result = json.loads(stored[0]['result_json'])
        self.assertEqual(result['facts']['observed_at'], before[0]['observed_at'])
        self.assertEqual(result['facts']['sha256'], 'fixture')
        self.assertEqual(result['analyzer_version'], ANALYSIS_VERSION)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM claims')['n'], 0)

    def test_stored_report_never_parses_or_writes_and_missing_latest_analysis_is_unknown(self):
        self.pair()
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['summary']['missing_analyses'], 2)
        prepare_source_analyses(self.store)
        before = list(self.store.db.iterdump())
        with Store(self.store.path, readonly=True) as reader:
            with (patch('wp_public_triage.source_triage.analyze_observation', side_effect=AssertionError('No parsing')),
                 patch('wp_public_triage.source_triage.analyze_front', side_effect=AssertionError('No parsing')),
                 patch('wp_public_triage.source_triage.published_links', side_effect=AssertionError('No parsing'))):
                self.assertEqual(source_triage_report(reader, as_of=self.clock)['summary']['origins_with_signals'], 1)
        self.assertEqual(before, list(self.store.db.iterdump()))
        newer = self.add('case/', BODY, kind='client', age=0)
        result = source_triage_report(self.store, as_of=self.clock)
        self.assertEqual(result['sites'], [])
        self.assertIn(newer, result['missing_observation_ids'])
        prepare_source_analyses(self.store)
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['sites'], [])

    def test_unanalysed_new_source_cannot_reuse_older_publication(self):
        self.pair()
        prepare_source_analyses(self.store)
        self.add('', BODY, age=0, kind='agency')
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['sites'], [])

    def test_readonly_database_without_new_table_remains_readable(self):
        self.pair()
        with self.store.transaction():
            self.store.db.execute('DROP TABLE source_analyses')
        with Store(self.store.path, readonly=True) as reader:
            report = source_triage_report(reader, as_of=self.clock)
            self.assertEqual(report['sites'], [])
            self.assertEqual(report['analysis_state'], 'not_prepared')
            self.assertEqual(report['summary']['missing_analyses'], 2)
            self.assertIsNone(reader.one("SELECT name FROM sqlite_master WHERE name='source_analyses'"))

    def test_older_analysis_version_is_retained_but_never_silently_reused(self):
        self.pair()
        prepare_source_analyses(self.store)
        with self.store.transaction():
            self.store.db.execute("UPDATE source_analyses SET analyzer_version='historical-fixture'")
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['sites'], [])
        self.assertEqual(prepare_source_analyses(self.store)['analyses_created'], 2)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM source_analyses')['n'], 4)

    def test_changed_transport_facts_do_not_borrow_incoherent_analysis(self):
        source, error = self.pair()
        prepare_source_analyses(self.store)
        with self.store.transaction():
            row = self.store.one('SELECT page_json FROM observations WHERE id=?', (error,))
            page = json.loads(row['page_json'])
            page['status'] = 403
            self.store.db.execute('UPDATE observations SET page_json=? WHERE id=?', (json.dumps(page), error))
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['sites'], [])

    def test_historical_cms_proof_survives_newer_markerless_response_on_same_url(self):
        first = self.add('', BODY, age=100, kind='agency')
        self.add('published/', '<h1>Nos projets</h1><a href="/case/">Projet</a>', age=30)
        self.add('case/', '<h1>Erreur serveur</h1>', status=500, age=20)
        self.add('', '<h1>Erreur serveur</h1>', status=500, age=10, kind='agency')
        prepare_source_analyses(self.store)
        report = source_triage_report(self.store, as_of=self.clock)
        self.assertEqual(report['summary']['origins_with_signals'], 1)
        self.assertEqual(report['sites'][0]['wordpress']['state'], 'historical_detected')
        self.assertEqual(report['sites'][0]['wordpress']['proof']['observation_id'], first)

    def test_observed_root_error_can_qualify_without_still_published_internal_link(self):
        first = self.add('', BODY, age=100, kind='agency')
        self.add('', '<h1>Erreur serveur</h1>', status=500, age=10, kind='agency')
        prepare_source_analyses(self.store)
        report = wordpress_anomaly_report(self.store, as_of=self.clock)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['sites'][0]['signals'][0]['url'], URL)
        self.assertEqual(report['sites'][0]['wordpress'][0]['proof']['observation_id'], first)
        self.add('', '', status=403, age=0, kind='agency')
        self.assertEqual(wordpress_anomaly_report(self.store, as_of=self.clock)['summary']['count'], 0)

    def test_future_source_role_does_not_reclassify_an_earlier_response(self):
        self.add('', BODY + '<a href="/case/">Projet</a>', age=20, kind='agency')
        self.add('case/', BODY, status=500, age=10, kind='client')
        self.add('case/', BODY, status=500, age=-3600, kind='project')
        prepare_source_analyses(self.store)
        self.assertEqual(source_triage_report(self.store, as_of=self.clock)['sites'], [])
        self.assertEqual(source_triage_report(self.store, as_of=self.clock + timedelta(hours=2))['summary']['origins_with_signals'], 1)

    def test_global_goal_includes_agency_without_creating_client_or_control_selection(self):
        self.pair()
        prepare_source_analyses(self.store)
        before = list(self.store.db.iterdump())
        with Store(self.store.path, readonly=True) as reader:
            with (patch('wp_public_triage.source_triage.analyze_observation', side_effect=AssertionError('No parsing')),
                  patch('wp_public_triage.source_triage.analyze_front', side_effect=AssertionError('No parsing')),
                  patch('wp_public_triage.source_triage.published_links', side_effect=AssertionError('No parsing'))):
                report = wordpress_anomaly_report(reader, as_of=self.clock)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['summary']['client_anomaly_sites'], 0)
        self.assertEqual(report['summary']['agency_anomaly_sites'], 1)
        self.assertEqual(report['eligible_wordpress_site_ids'], [])
        self.assertEqual(report['unchecked_wordpress_site_ids'], [])
        case = report['sites'][0]
        self.assertEqual(case['roles'], ['agency'])
        signal = case['signals'][0]
        self.assertEqual(signal['channel'], 'agency_html')
        self.assertEqual(signal['link_proofs'][0]['evidence']['kind'], 'published_internal_link')
        self.assertEqual(before, list(self.store.db.iterdump()))

    def make_client(self, url=URL):
        parent, site_id = additional_parent(self.store, url)
        date = (self.clock - timedelta(seconds=100)).isoformat()
        with self.store.transaction():
            row = self.store.one("SELECT o.id,o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client'", (parent,))
            page = json.loads(row['page_json'])
            page.update(text=BODY, fetched_at=date)
            self.store.db.execute('UPDATE observations SET observed_at=?,page_json=? WHERE id=?', (date, json.dumps(page), row['id']))
        qualify_batch(self.store, parent)
        analyze_front_batch(self.store, parent)
        return parent, site_id

    def test_same_identity_client_and_agency_count_once_in_client_bucket(self):
        parent, site_id = self.make_client()
        self.pair()
        prepare_source_analyses(self.store)
        report = wordpress_anomaly_report(self.store, as_of=self.clock)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['summary']['client_anomaly_sites'], 1)
        self.assertEqual(report['summary']['agency_anomaly_sites'], 0)
        self.assertEqual(report['sites'][0]['roles'], ['client', 'agency'])
        self.assertEqual(report['eligible_wordpress_site_ids'], [site_id])

    def test_human_rejected_client_is_not_reintroduced_by_its_agency_role(self):
        parent, site_id = self.make_client()
        self.pair()
        prepare_source_analyses(self.store)
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (site_id,))
        with self.store.transaction():
            self.store.db.execute('INSERT INTO reviews(relation_id,decision,reason,actor,reviewed_at) VALUES (?,?,?,?,?)',
                (relation['id'], 'rejected', 'Exclusion de fixture', 'owner', self.clock.isoformat()))
        self.assertEqual(wordpress_anomaly_report(self.store, as_of=self.clock)['summary']['count'], 0)

    def test_agency_client_aliases_merge_only_with_proved_permanent_root_alias(self):
        parent, client_id = self.make_client('https://www.agency.example/')
        source, error = self.pair()
        agency_id = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (parent,))['agency_id']
        batch = self.store.create_batch(configuration())
        with self.store.transaction():
            task = self.store.enqueue(batch, agency_id, 'https://www.agency.example/', 'client')
        record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)),
                    html_page('https://www.agency.example/', '', status=500,
                              fetched_at=(self.clock - timedelta(seconds=5)).isoformat()))
        qualify_batch(self.store, batch)
        analyze_front_batch(self.store, batch)
        prepare_source_analyses(self.store)
        self.assertEqual(wordpress_anomaly_report(self.store, as_of=self.clock)['summary']['count'], 2)
        own_id = self.store.one('SELECT site_id FROM organizations WHERE id=?', (self.agency,))['site_id']
        with self.store.transaction():
            self.store.db.execute('INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)',
                (own_id, source, URL, 'https://www.agency.example/', 301))
        report = wordpress_anomaly_report(self.store, as_of=self.clock)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['summary']['client_anomaly_sites'], 1)
        self.assertEqual(report['summary']['agency_anomaly_sites'], 0)
        self.assertEqual(set(report['sites'][0]['site_ids']), {own_id, client_id})
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (client_id,))
        with self.store.transaction():
            self.store.db.execute('INSERT INTO reviews(relation_id,decision,reason,actor,reviewed_at) VALUES (?,?,?,?,?)',
                (relation['id'], 'rejected', 'Alias exclu de fixture', 'owner', self.clock.isoformat()))
        self.assertEqual(wordpress_anomaly_report(self.store, as_of=self.clock)['summary']['count'], 0)


if __name__ == '__main__':
    unittest.main()
