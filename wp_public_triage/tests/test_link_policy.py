"""Known protected-email anchors remain distinct from public HTTP documents."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import wordpress_anomaly_report
from wp_public_triage.link_policy import (all_publication_proofs_are_helpers, is_technical_helper_proof,
    prepare_link_policy_assessments, read_link_policy_assessments)
from wp_public_triage.path_expansion import expansion_candidates
from wp_public_triage.paths import create_path_check, published_links, run_path_check
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


URL = 'https://client.example/'
TOKEN = 'AbCdEF0123456789' * 6
BODY = '<meta name="generator" content="WordPress 6.8"><h1>Entreprise de fixture</h1>'
SCRIPT = '''<script id="sc_protected_emails_script-js-extra">var sc_protected_emails_vars={"ajax_url":"https://client.example/wp-admin/admin-ajax.php"};</script>'''
HELPER = '<p>Mail : <a class="button sc_protected_email" href="' + TOKEN + '">Cliquez ici</a></p>'


class LinkPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'triage.sqlite3'
        self.store = Store(self.path)
        self.parent, self.sid = additional_parent(self.store, URL)
        self.network = patch('socket.create_connection', side_effect=AssertionError('No network in link-policy fixtures'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def historic_pass(self, *, pages=2, stop_after=None, body=BODY + HELPER + SCRIPT):
        batch = create_path_check(self.store, 'all', [self.sid], pages_per_site=pages)
        collector = FakeCollector({URL: html_page(URL, body, fetched_at=now()),
            URL + TOKEN: html_page(URL + TOKEN, '<h1>404</h1>', status=404, fetched_at=now())})
        # Reproduce the historical parser which kept href but ignored class.
        with patch('wp_public_triage.paths.is_protected_email_anchor', return_value=False):
            run_path_check(self.store, batch, collector=collector, progress=lambda _: None, stop_after=stop_after)
        return batch

    def source(self, batch):
        return self.store.one('SELECT o.* FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?', (batch, URL))

    def test_common_parser_excludes_exact_class_but_keeps_ordinary_opaque_and_contact_urls(self):
        body = BODY + HELPER + SCRIPT + '<a href="/contact/">Contact</a>'
        body += '<a href="/ordinary-' + TOKEN + '">Document</a>'
        body += '<a class="sc_protected_email_suffix" href="/near-class/">Document</a>'
        result = published_links(html_page(URL, body, fetched_at=now()))
        urls = {link['url'] for link in result['links']}
        self.assertNotIn(URL + TOKEN, urls)
        self.assertEqual(urls, {URL + 'contact/', URL + 'ordinary-' + TOKEN, URL + 'near-class/'})

    def test_explicit_preparation_is_incremental_with_original_class_script_date_and_sha(self):
        batch = self.historic_pass(pages=1)
        before = self.store.rows('SELECT * FROM observations')
        report = prepare_link_policy_assessments(self.store)
        self.assertEqual(report['assessments_created'], 1)
        self.assertEqual(report['helper_links'], 1)
        self.assertEqual(prepare_link_policy_assessments(self.store)['assessments_created'], 0)
        row = self.source(batch)
        index = read_link_policy_assessments(self.store)
        result = index[row['id']]
        self.assertEqual(result['facts']['source_observed_at'], row['observed_at'])
        self.assertEqual(result['facts']['source_sha256'], 'fixture')
        self.assertEqual(result['helpers'][0]['anchor_class'], 'sc_protected_email')
        self.assertEqual(result['helpers'][0]['script_facts'][0]['ajax_url'], 'https://client.example/wp-admin/admin-ajax.php')
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM reviews')['n'], 0)

    def test_historical_helper_404_is_excluded_without_erasing_response_or_old_analysis(self):
        batch = self.historic_pass()
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 1)
        observations = self.store.rows('SELECT * FROM observations')
        analyses = self.store.rows('SELECT * FROM path_analyses')
        prepare_link_policy_assessments(self.store)
        result = wordpress_anomaly_report(self.store)
        self.assertEqual(result['summary']['count'], 0)
        self.assertIn('technical_helper_not_document', [row['reason'] for row in result['excluded']])
        self.assertEqual(observations, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(analyses, self.store.rows('SELECT * FROM path_analyses'))

    def test_pending_committed_helper_is_skipped_without_get_attempt_or_new_quota(self):
        batch = self.historic_pass(stop_after=1)
        original = self.store.batch(batch)['config']
        before = self.store.rows('SELECT * FROM observations')
        prepare_link_policy_assessments(self.store)
        result = run_path_check(self.store, batch, collector=FakeCollector({}), progress=lambda _: None)
        helper = self.store.one('SELECT * FROM tasks WHERE batch_id=? AND url=?', (batch, URL + TOKEN))
        self.assertEqual(helper['state'], 'skipped')
        self.assertEqual(helper['error'], 'technical_helper_not_document')
        self.assertEqual(helper['attempts'], 0)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(self.store.batch(batch)['config'], original)
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))

    def test_planner_filters_historical_helper_facts_without_parsing_on_read(self):
        body = BODY + HELPER + SCRIPT + '<a href="/contact/">Contact</a><a href="/ordinary-' + TOKEN + '">Document</a>'
        self.historic_pass(pages=1, body=body)
        prepare_link_policy_assessments(self.store)
        before = list(self.store.db.iterdump())
        with Store(self.path, readonly=True) as reader:
            with (patch('wp_public_triage.link_policy._assessment', side_effect=AssertionError('No analysis on read')),
                  patch('wp_public_triage.link_policy._HelperLinks.feed', side_effect=AssertionError('No parser on read'))):
                plan = expansion_candidates(reader, owner='fixture')
                wordpress_anomaly_report(reader)
                read_link_policy_assessments(reader)
        self.assertEqual({c['url'] for s in plan['sites'] for c in s['candidates']},
                         {URL + 'contact/', URL + 'ordinary-' + TOKEN})
        self.assertEqual(before, list(self.store.db.iterdump()))

    def test_fingerprint_and_date_mismatches_never_reuse_old_classification(self):
        batch = self.historic_pass(pages=1)
        prepare_link_policy_assessments(self.store)
        row = self.source(batch)
        with self.store.transaction():
            page = json.loads(row['page_json'])
            page['sha256'] = 'changed'
            self.store.db.execute('UPDATE observations SET page_json=? WHERE id=?', (dumps(page), row['id']))
        self.assertEqual(read_link_policy_assessments(self.store), {})

    def test_latest_assessment_does_not_classify_unrelated_normal_anchor_same_url(self):
        body = BODY + HELPER + SCRIPT + '<a href="' + TOKEN + '">Document ordinaire</a>'
        batch = self.historic_pass(pages=1, body=body)
        prepare_link_policy_assessments(self.store)
        row = self.source(batch)
        assessed = read_link_policy_assessments(self.store)
        helper = assessed[row['id']]['helpers'][0]
        facts = assessed[row['id']]['facts']
        proof = {**facts, **helper, 'kind': 'published_internal_link'}
        self.assertTrue(is_technical_helper_proof(proof, assessed))
        ordinary = {**proof, 'locator': 'line:1:999999/a@href', 'anchor': 'Document ordinaire'}
        self.assertFalse(is_technical_helper_proof(ordinary, assessed))
        self.assertFalse(all_publication_proofs_are_helpers([{'evidence': proof}, {'evidence': ordinary}], assessed))

    def test_readonly_old_schema_never_creates_assessment_table(self):
        with self.store.transaction():
            self.store.db.execute('DROP TABLE link_policy_assessments')
        with Store(self.path, readonly=True) as reader:
            self.assertEqual(read_link_policy_assessments(reader), {})
            self.assertIsNone(reader.one("SELECT name FROM sqlite_master WHERE name='link_policy_assessments'"))


if __name__ == '__main__':
    unittest.main()
