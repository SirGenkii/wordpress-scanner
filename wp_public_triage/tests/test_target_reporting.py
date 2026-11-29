"""The requested fifty-case target is separate from historical review alerts."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.dashboard import snapshot, revision
from wp_public_triage.storage import Store, dumps
from wp_public_triage.target_reporting import export_anomaly_report, export_anomaly_target


class TargetReportingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'triage.sqlite3')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_progress_is_a_dated_snapshot_read_without_analysis_or_network(self):
        value = {'id': 'aaaaaaaaaaaa', 'created_at': '2026-11-25T00:00:00+00:00',
                 'state': 'running', 'config': {'target': 50}, 'actions': [],
                 'last_inventory_summary': {'count': 2}, 'last_inventory_site_ids': [1, 2],
                 'last_inventory_at': '2026-11-25T00:01:00+00:00'}
        with self.store.transaction():
            self.store.db.execute('INSERT INTO metadata(key,value) VALUES (?,?)', ('hunt:aaaaaaaaaaaa', dumps(value)))
        before = self.store.rows('SELECT * FROM metadata')
        with Store(self.store.path, readonly=True) as reader:
            with patch('socket.create_connection', side_effect=AssertionError('No network')):
                result = snapshot(reader)
                self.assertEqual(result['hunt']['summary']['count'], 2)
                self.assertEqual(result['hunt']['target'], 50)
                self.assertEqual(result['hunt']['counted_at'], value['last_inventory_at'])
        self.assertEqual(before, self.store.rows('SELECT * FROM metadata'))
        first = revision(self.store)
        value['state'] = 'interrupted'
        with self.store.transaction():
            self.store.db.execute('UPDATE metadata SET value=? WHERE key=?', (dumps(value), 'hunt:aaaaaaaaaaaa'))
        self.assertNotEqual(first, revision(self.store))

    def test_export_has_strict_count_and_escapes_collected_text(self):
        report = {'generated_at': '2026-11-25T00:00:00+00:00', 'summary': {'count': 1, 'checked_wordpress_sites': 4, 'unchecked_wordpress_sites': 3, 'probable_wordpress_sites': 2},
                  'limitations': ['Cause inconnue.'], 'sites': [{'canonical_site_id': 1, 'sites': ['https://client.example'],
                    'wordpress': [{'state': 'historical_detected', 'proof': {'url': 'https://client.example/', 'observed_at': '2026-11-24T00:00:00+00:00', 'observation_id': 10}}],
                    'signals': [{'url': 'https://client.example/service/', 'observed_at': '2026-11-25T00:00:00+00:00', 'observation_id': 12,
                                 'findings': [{'summary': '<img src=x onerror=alert(1)>'}], 'link_proofs': []}]}]}
        with Store(self.store.path, readonly=True) as reader:
            with patch('wp_public_triage.target_reporting.wordpress_anomaly_report', return_value=report):
                result = export_anomaly_target(reader, self.root / 'report')
        html = (self.root / 'report/index.html').read_text()
        self.assertIn('1 / 50', html)
        self.assertIn('hors compteur strict', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;img', html)
        self.assertEqual(result['network_calls'], 0)
        self.assertEqual(json.loads((self.root / 'report/anomalies.json').read_text()), report)

    def test_checkpoint_export_reuses_exact_snapshot_without_recomputing(self):
        report = {'generated_at': '2026-11-25T00:00:00+00:00',
                  'summary': {'count': 0, 'checked_wordpress_sites': 4,
                              'unchecked_wordpress_sites': 3, 'probable_wordpress_sites': 2},
                  'limitations': ['Constats datés.'], 'sites': []}
        with patch('wp_public_triage.target_reporting.wordpress_anomaly_report',
                   side_effect=AssertionError('Checkpoint must not be recomputed')):
            result = export_anomaly_report(report, self.root / 'checkpoint')
        self.assertEqual(result['summary'], report['summary'])
        self.assertEqual(result['network_calls'], 0)
        self.assertEqual(json.loads((self.root / 'checkpoint/anomalies.json').read_text()), report)

    def test_site_profiles_are_disjoint_prioritized_and_deduplicate_urls_without_dropping_observations(self):
        def signal(url, code, observation_id, *, evidence=None):
            return {'url': url, 'observed_at': '2026-11-25T00:00:00+00:00', 'observation_id': observation_id,
                    'findings': [{'code': code, 'summary': 'Constat synthétique', 'evidence': evidence or []}], 'link_proofs': []}
        def case(site_id, name, signals):
            return {'canonical_site_id': site_id, 'sites': ['https://' + name + '.example'], 'roles': ['client'],
                    'wordpress': [{'state': 'current_detected', 'proof': {'url': 'https://' + name + '.example/',
                        'observed_at': '2026-11-24T00:00:00+00:00', 'observation_id': site_id}}], 'signals': signals}
        missing = signal('https://missing.example/contact/', 'http_page_missing', 11)
        cases = [case(1, 'missing', [missing, {**missing, 'observation_id': 12}]),
                 case(2, 'mixed-missing', [signal('https://mixed-missing.example/one/', 'declared_error_page', 21),
                                         signal('https://mixed-missing.example/two/', 'http_page_missing', 22)]),
                 case(3, 'server', [signal('https://server.example/one/', 'http_page_missing', 31),
                                    signal('https://server.example/two/', 'wordpress_critical_error', 32)]),
                 case(4, 'declared', [signal('https://declared.example/contact/', 'declared_error_page', 41)]),
                 case(5, 'other', [signal('https://other.example/', 'maintenance_message', 51)]),
                 case(6, 'browser-server', [signal('https://browser-server.example/app/', 'main_document_http_error', 61,
                                                  evidence=[{'status': 503}])])]
        report = {'generated_at': '2026-11-25T00:00:00+00:00', 'sites': cases,
                  'summary': {'count': 6, 'checked_wordpress_sites': 10, 'unchecked_wordpress_sites': 0, 'probable_wordpress_sites': 0},
                  'limitations': ['Observations datées ; cause inconnue.']}
        before = json.dumps(report, sort_keys=True)
        output = self.root / 'profiles'
        result = export_anomaly_report(report, output)
        self.assertEqual(result['summary']['count'], 6)
        self.assertEqual(result['presentation']['primary_category_counts'], {
            'server_runtime': 2, 'http_404_410': 2, 'declared_http_200': 1, 'other_signal': 1})
        self.assertEqual(result['presentation']['single_url_sites'], 4)
        with (output / 'sites.csv').open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 6)
        self.assertEqual(len({row['site_id_canonique'] for row in rows}), 6)
        self.assertEqual({row['site_id_canonique'] for row in rows[:2]}, {'3', '6'})
        by_id = {row['site_id_canonique']: row for row in rows}
        self.assertEqual(by_id['1']['nombre_urls_en_anomalie'], '1')
        self.assertEqual(by_id['1']['dates_constats'], '2026-11-25T00:00:00+00:00')
        self.assertIn('Une seule URL', by_id['1']['profil_constats'])
        self.assertEqual(by_id['2']['categorie_principale'], 'Page HTTP 404 / 410')
        self.assertIn('Page d’erreur déclarée sous HTTP 200', by_id['2']['profil_constats'])
        self.assertEqual(by_id['3']['categorie_principale'], 'Erreur serveur ou d’exécution')
        with (output / 'anomalies.csv').open(newline='') as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 9)
        html = (output / 'index.html').read_text()
        self.assertIn('4 sites avec une seule URL signalée', html)
        self.assertIn('Catégories principales exclusives', html)
        self.assertLess(html.index('<h2>https://server.example'), html.index('<h2>https://missing.example'))
        self.assertEqual(before, json.dumps(report, sort_keys=True))
        self.assertEqual(json.loads((output / 'anomalies.json').read_text()), report)

    def test_browser_document_410_is_a_missing_http_page_and_not_a_soft_error(self):
        report = {'generated_at': '2026-11-25T00:00:00+00:00',
                  'summary': {'count': 1, 'checked_wordpress_sites': 1, 'unchecked_wordpress_sites': 0, 'probable_wordpress_sites': 0},
                  'limitations': [], 'sites': [{'canonical_site_id': 1, 'sites': ['https://client.example'],
                      'wordpress': [{'state': 'current_detected', 'proof': {'url': 'https://client.example/',
                          'observed_at': '2026-11-24T00:00:00+00:00', 'observation_id': 1}}],
                      'signals': [{'url': 'https://client.example/gone/', 'observed_at': '2026-11-25T00:00:00+00:00',
                          'observation_id': 2, 'findings': [{'code': 'main_document_http_error',
                              'summary': 'Réponse HTTP 410', 'evidence': [{'status': 410}]}], 'link_proofs': []}]}]}
        result = export_anomaly_report(report, self.root / 'browser410')
        self.assertEqual(result['presentation']['primary_category_counts']['http_404_410'], 1)
        self.assertEqual(result['presentation']['primary_category_counts']['server_runtime'], 0)
        self.assertEqual(result['presentation']['primary_category_counts']['declared_http_200'], 0)


if __name__ == '__main__':
    unittest.main()
