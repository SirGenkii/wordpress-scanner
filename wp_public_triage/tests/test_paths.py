"""Published-link attribution, refusal, resume and report regressions."""
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.corpus import corpus_snapshot
from wp_public_triage.paths import _filter_excluded_path_sites, _prioritize_observed_errors, _root_scope_alias, create_path_check, export_path_report, path_report, published_links, run_path_check
from wp_public_triage.pipeline import record_page
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
from wp_public_triage.tests.test_refresh import additional_parent


URL = "https://client.example/"
BODY = '<meta name="generator" content="WordPress 6.8"><h1>Entreprise de fixture</h1><p>Interventions, entretien et dépannage pour les particuliers et professionnels.</p>'


class PublishedLinksTests(unittest.TestCase):
    def links(self, body):
        return published_links(html_page(URL, BODY + body, fetched_at=now()))

    def test_published_anchors_priority_dedup_and_exact_evidence(self):
        result = self.links('<a href="/actualites/">Actualités</a><nav><a href="/services/#suite">Nos services</a><a href="/contact/">Obtenir un devis</a><a href="/contact/">Obtenir un devis</a></nav>')
        self.assertEqual([r["role"] for r in result["links"]], ["contact", "service", "page"])
        link = result["links"][1]
        self.assertEqual(link["href_exact"], "/services/#suite")
        self.assertEqual(link["url"], URL + "services/")
        self.assertEqual(link["source_url"], URL)
        self.assertTrue(link["locator"].endswith("/a@href"))
        self.assertEqual(link["anchor"], "Nos services")

    def test_actions_files_queries_external_www_subdomain_hidden_nofollow_inert_are_excluded(self):
        hrefs = ['/wp-admin/', '/wp-login.php', '/cart/', '/panier/', '/wp-json/', '/cdn-cgi/l/email-protection#encrypted', '/%63dn-cgi/l/email-protection', '/contact/?lang=fr', '/f.pdf', 'https://www.client.example/contact/', 'https://sub.client.example/', 'https://other.example/', 'javascript:alert(1)', 'mailto:a@example.org', '#section', '/%77p-admin/']
        hrefs.extend(['/login', '/intranet/', '/auth/signin'])
        html = ''.join(f'<a href="{href}">Lien</a>' for href in hrefs)
        html += '<a href="/nofollow/" rel="nofollow">Lien</a><div hidden><a href="/hidden/">X</a></div><template><a href="/inert/">X</a></template><a href="/visible/">OK</a>'
        self.assertEqual([r["url"] for r in self.links(html)["links"]], [URL + "visible/"])

    def test_base_is_honored_without_attributing_foreign_links_to_local_host(self):
        self.assertEqual(self.links('<base href="https://other.example/"><a href="/contact/">Contact</a>')["links"], [])
        self.assertEqual(self.links('<base href="/secteur/"><a href="contact/">Contact</a>')["links"][0]["url"], URL + "secteur/contact/")

    def test_refused_partial_expired_and_challenge_sources_do_not_enqueue(self):
        for changes in ({"status": 403}, {"truncated": True}, {"raw_expired": True}, {"error": "challenge anti-robot"}):
            with self.subTest(changes=changes):
                self.assertEqual(published_links(html_page(URL, '<a href="/contact/">Contact</a>', **changes))["links"], [])

    def test_parser_limits_are_explicit(self):
        result = self.links(''.join(f'<a href="/service-{i}/">Service</a>' for i in range(600)))
        self.assertEqual(len(result["links"]), 500)
        self.assertIn("anchor_limit", result["limits"])

    def test_shared_platform_path_does_not_expand_to_other_tenants(self):
        page = html_page('https://sites.google.com/view/client/', '<a href="/view/other/">Autre</a><a href="/view/client/contact">Contact</a>')
        self.assertEqual([r["url"] for r in published_links(page)["links"]], ['https://sites.google.com/view/client/contact'])

    def test_root_alias_scope_requires_a_received_permanent_connected_www_chain(self):
        www = 'https://www.client.example/'
        valid = html_page(URL, BODY, final_url=www,
                          redirects=[{'url': URL, 'destination': www, 'status': 301}])
        self.assertEqual(_root_scope_alias(valid, URL.rstrip('/')), www.rstrip('/'))
        for changes in ({'status': 403}, {'error': 'TLS failed'}, {'external_redirect': True},
                        {'redirects': [{'url': URL, 'destination': www, 'status': 302}]},
                        {'redirects': [{'url': URL + 'service/', 'destination': www, 'status': 301}]},
                        {'final_url': www + 'service/'},
                        {'final_url': 'https://foreign.example/', 'redirects': [{'url': URL, 'destination': 'https://foreign.example/', 'status': 301}]},
                        {'redirects': []}):
            with self.subTest(changes=changes):
                self.assertIsNone(_root_scope_alias({**valid, **changes}, URL.rstrip('/')))


class PathCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "corpus.sqlite3")
        self.parent, self.site_id = additional_parent(self.store, URL)
        self.socket = patch('socket.create_connection', side_effect=AssertionError('No network in path fixtures'))
        self.socket.start()

    def tearDown(self):
        self.socket.stop()
        self.store.close()
        self.temp.cleanup()

    def collector(self):
        return FakeCollector({
            URL: html_page(URL, BODY + '<a href="/services/">Services</a><a href="/contact/">Contact</a><a href="/legal/">Mentions légales</a>', fetched_at=now()),
            URL + 'contact/': html_page(URL + 'contact/', BODY, fetched_at=now()),
            URL + 'services/': html_page(URL + 'services/', '<h1>Page introuvable</h1>', status=404, fetched_at=now()),
            URL + 'legal/': html_page(URL + 'legal/', BODY, fetched_at=now())})

    def run_check(self, batch, collector=None, **options):
        return run_path_check(self.store, batch, collector=collector or self.collector(), progress=lambda _: None, **options)

    def test_end_to_end_missing_published_service_preserves_source_and_corpus(self):
        original = {table: self.store.rows('SELECT * FROM ' + table) for table in ('relations', 'claims', 'reviews', 'business_reviews', 'site_notes')}
        before = corpus_snapshot(self.store)
        batch = create_path_check(self.store, 'all', [self.site_id])
        report = self.run_check(batch)
        self.assertEqual(report['state'], 'complete')
        self.assertEqual(report['summary']['observed_pages'], 4)
        self.assertEqual(report['summary']['alert_sites'], 1)
        broken = next(p for p in report['pages'] if p['status'] == 404)
        self.assertEqual(broken['triage']['state'], 'needs_review')
        proof = broken['edges'][0]['evidence']
        self.assertEqual(proof['source_url'], URL)
        self.assertEqual(proof['anchor'], 'Services')
        self.assertIsNotNone(proof['source_observation_id'])
        self.assertTrue(proof['source_observed_at'])
        after = corpus_snapshot(self.store)
        self.assertEqual(len(before['sites']), len(after['sites']))
        self.assertEqual(before['sites'][0]['cms'], after['sites'][0]['cms'])
        self.assertNotIn(batch, [b['id'] for b in after['batches']])
        for table, rows in original.items():
            self.assertEqual(self.store.rows('SELECT * FROM ' + table), rows)

    def test_quota_and_resume_do_not_create_new_requests_or_observations(self):
        batch = create_path_check(self.store, self.parent, [self.site_id], pages_per_site=2)
        collector = self.collector()
        report = self.run_check(batch, collector, stop_after=1)
        self.assertEqual(report['state'], 'paused')
        self.assertEqual(len(report['pages']), 2)
        self.assertEqual(collector.calls, [URL])
        self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, URL + 'contact/'])
        before = self.store.rows('SELECT * FROM observations')
        self.run_check(batch, collector)
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(collector.calls, [URL, URL + 'contact/'])

    def test_priority_url_configuration_is_optional_normalized_and_bounded_before_creation(self):
        for invalid in (URL, {}, True, [None], ['ftp://client.example/a'],
                        ['https://user:secret@client.example/a'], [URL + '?action=delete'],
                        ['https://client.example/' + 'a' * 4096], [URL] * 51):
            with self.subTest(invalid=repr(invalid)[:80]), self.assertRaises(ValueError):
                create_path_check(self.store, 'all', [self.site_id], priority_urls=invalid)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches WHERE source='path_check'")['n'], 0)
        default = create_path_check(self.store, 'all', [self.site_id])
        self.assertNotIn('priority_urls', self.store.batch(default)['config'])
        batch = create_path_check(self.store, 'all', [self.site_id],
                                  priority_urls=['https://CLIENT.example/commande/#partie', URL + 'commande/'])
        self.assertEqual(self.store.batch(batch)['config']['priority_urls'], [URL + 'commande/'])
        fifty = [URL + 'page-' + str(i) + '/' for i in range(50)]
        bounded = create_path_check(self.store, 'all', [self.site_id], priority_urls=fifty)
        self.assertEqual(self.store.batch(bounded)['config']['priority_urls'], fifty)

    def test_explicit_recheck_precedes_page_cap_without_renewing_an_old_error_and_survives_resume(self):
        target = URL + 'ancienne-prestation/'
        agency = self.store.one('SELECT id FROM organizations')['id']
        with self.store.transaction():
            old_task = self.store.enqueue(self.parent, agency, target, 'client')
        record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (old_task,)),
                    html_page(target, '', status=500,
                              fetched_at=(datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()))
        contacts = [URL + 'contact-' + str(i) + '/' for i in range(1, 6)]
        body = BODY + ''.join('<a href="' + url + '">Contact</a>' for url in contacts)
        body += '<a href="' + target + '">Notre ancienne prestation</a>'
        pages = {url: html_page(url, BODY, fetched_at=now()) for url in [target, *contacts]}
        pages[URL] = html_page(URL, body, fetched_at=now())
        collector = FakeCollector(pages)
        batch = create_path_check(self.store, 'all', [self.site_id], pages_per_site=5,
                                  priority_urls=[URL + 'absente/', target])
        report = self.run_check(batch, collector, stop_after=1)
        self.assertEqual(collector.calls, [URL])
        self.assertEqual(report['summary']['alert_sites'], 0)
        queued = next(page for page in report['pages'] if page['url'] == target)
        proof = queued['edges'][0]['evidence']
        self.assertEqual(proof['selection_reason'], 'explicit_published_recheck')
        self.assertNotIn('previous_http_error_status', proof)
        self.assertEqual(proof['source_url'], URL)
        self.assertEqual(proof['source_sha256'], report['pages'][0]['sha256'])
        self.assertEqual(len(report['pages']), 5)
        self.assertEqual(report['state'], 'paused')
        report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, target, *contacts[:3]])
        self.assertEqual(report['summary']['alert_sites'], 0)
        self.assertEqual(self.store.batch(batch)['config']['priority_urls'], [URL + 'absente/', target])
        before = self.store.rows('SELECT * FROM observations')
        self.run_check(batch, collector)
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(collector.calls, [URL, target, *contacts[:3]])

    def test_explicit_priorities_never_add_unpublished_out_of_scope_utility_or_query_urls(self):
        excluded = ['https://foreign.example/offre/', 'https://www.client.example/contact/',
                    URL + 'wp-admin/', URL + 'espace-prive/', URL + 'offre/?lang=fr', URL + 'absente/']
        body = BODY + ''.join('<a href="' + url + '">Contact offre</a>' for url in excluded[:-1])
        body += '<a href="/contact/">Contact</a>'
        collector = FakeCollector({URL: html_page(URL, body, fetched_at=now()),
                                   URL + 'contact/': html_page(URL + 'contact/', BODY, fetched_at=now())})
        batch = create_path_check(self.store, 'all', [self.site_id], priority_urls=excluded)
        report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, URL + 'contact/'])
        self.assertEqual([page['url'] for page in report['pages']], [URL, URL + 'contact/'])
        self.assertTrue(all('selection_reason' not in edge['evidence']
                            for page in report['pages'] for edge in page['edges']))

    def test_prioritized_www_url_still_requires_a_received_permanent_root_alias(self):
        www = 'https://www.client.example/'
        for proved in (False, True):
            with self.subTest(proved=proved):
                batch = create_path_check(self.store, 'all', [self.site_id], pages_per_site=2,
                                          priority_urls=[www + 'ancienne-prestation/'])
                source = html_page(URL, BODY + '<a href="' + www + 'ancienne-prestation/">Notre prestation</a>',
                                   final_url=www if proved else URL,
                                   redirects=[{'url': URL, 'destination': www, 'status': 301}] if proved else [],
                                   fetched_at=now())
                collector = FakeCollector({URL: source, www + 'ancienne-prestation/':
                                           html_page(www + 'ancienne-prestation/', BODY, fetched_at=now())})
                sites = self.store.rows('SELECT * FROM sites ORDER BY id')
                report = self.run_check(batch, collector)
                self.assertEqual(collector.calls, [URL, www + 'ancienne-prestation/'] if proved else [URL])
                self.assertEqual(self.store.rows('SELECT * FROM sites ORDER BY id'), sites)
                if proved:
                    proof = report['pages'][1]['edges'][0]['evidence']
                    self.assertEqual(proof['selection_reason'], 'explicit_published_recheck')
                    self.assertEqual(proof['scope_alias_observation_id'], report['pages'][0]['observation_id'])

    def test_unchanged_refusal_is_reused_without_network_and_not_an_alert(self):
        # A recent refusal is authoritative even when an older homepage worked.
        with self.store.transaction():
            t = self.store.enqueue(self.parent, self.store.one('SELECT id FROM organizations')['id'], URL + 'refusal/', 'client')
        record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (t,)), html_page(URL + 'refusal/', '', status=403, fetched_at=now()))
        batch = create_path_check(self.store, 'all', [self.site_id], priority_urls=[URL + 'refusal/'])
        collector = self.collector()
        collector.pages[URL]['text'] += '<a href="/refusal/">Page de service</a>'
        report = self.run_check(batch, collector)
        refused = next(p for p in report['pages'] if p['status'] == 403)
        self.assertIsNotNone(refused['reused_observation_id'])
        self.assertNotIn(URL + 'refusal/', collector.calls)
        self.assertEqual(refused['triage']['state'], 'unknown')

    def test_checkpoint_after_observation_commit_recovers_analysis_and_links(self):
        batch = create_path_check(self.store, 'all', [self.site_id])
        with patch('wp_public_triage.paths._analyze_and_queue', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_check(batch)
        self.assertEqual(self.store.batch(batch)['state'], 'interrupted')
        collector = self.collector()
        report = self.run_check(batch, collector)
        self.assertNotIn(URL, collector.calls)
        self.assertEqual(report['summary']['observed_pages'], 4)

    def test_ledger_budget_and_deadline_survive_resume(self):
        batch = create_path_check(self.store, 'all', [self.site_id])
        config = self.store.batch(batch)['config']
        config['max_gets'] = 1
        with self.store.transaction():
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
        collector = self.collector()
        def counted(url, **kwargs):
            # Exercise the real reservation, without a network call or host wait.
            with self.store.transaction():
                self.store.db.execute('INSERT INTO http_calls(batch_id,task_id,url,reserved_at) VALUES (?,?,?,?)', (batch, kwargs['before_request'].task_id, url, now()))
            return collector(url, **kwargs)
        result = self.run_check(batch, counted)
        self.assertEqual(result['state'], 'limited')
        self.assertEqual(result['summary']['http_gets'], 1)
        self.run_check(batch, counted)
        self.assertEqual(collector.calls, [URL])
        with self.store.transaction():
            self.store.db.execute('UPDATE batches SET elapsed_seconds=600 WHERE id=?', (batch,))
        self.run_check(batch, counted)
        self.assertEqual(collector.calls, [URL])

    def test_report_is_read_only_after_expiration_and_export_escapes_untrusted_data(self):
        batch = create_path_check(self.store, 'all', [self.site_id])
        collector = self.collector()
        collector.pages[URL]['text'] += '<a href="/services/">&lt;img src=x onerror=alert(1)&gt;</a>'
        self.run_check(batch, collector)
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with self.store.transaction():
            self.store.db.execute('UPDATE observations SET raw_expires_at=?', (past,))
        with Store(self.store.path, readonly=True) as reader:
            with patch('wp_public_triage.paths.collect_page', side_effect=AssertionError('Read only')):
                report = path_report(reader, batch)
                exported = export_path_report(reader, batch, self.root / 'export')
        self.assertEqual(report['summary']['alert_sites'], 1)
        html = (self.root / 'export/index.html').read_text()
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;img', html)
        self.assertEqual(exported['summary']['api_calls'], 0)
        with (self.root / 'export/paths.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 4)
        self.assertNotIn('"text":', (self.root / 'export/paths.json').read_text())

    def test_invalid_limits_and_unknown_site_are_rejected_before_collection(self):
        for value in (0, 21, True, False, 20.0, '20', None):
            with self.assertRaises(ValueError):
                create_path_check(self.store, 'all', [self.site_id], pages_per_site=value)
        with self.assertRaises(ValueError):
            create_path_check(self.store, 'all', [9999])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches WHERE source='path_check'")['n'], 0)

    def test_explicit_twenty_pages_keeps_default_five_and_existing_quotas_and_proofs(self):
        ordinary = create_path_check(self.store, 'all', [self.site_id])
        ordinary_before = self.store.batch(ordinary)
        self.assertEqual(ordinary_before['config']['pages_per_site'], 5)
        deep = create_path_check(self.store, 'all', [self.site_id], pages_per_site=20)
        links = ''.join(f'<a href="/service-{i}/">Service {i}</a>' for i in range(25))
        pages = {URL: html_page(URL, BODY + links, fetched_at=now())}
        pages.update({URL + f'service-{i}/': html_page(URL + f'service-{i}/', BODY, fetched_at=now()) for i in range(25)})
        collector = FakeCollector(pages)
        claims = self.store.rows('SELECT * FROM claims')
        report = self.run_check(deep, collector)
        self.assertEqual(report['state'], 'complete')
        self.assertEqual(report['summary']['observed_pages'], 20)
        self.assertEqual(len(collector.calls), 20)
        self.assertEqual(report['limits']['pages_per_site'], 20)
        self.assertEqual({key: report['limits'][key] for key in ('max_gets', 'max_seconds', 'max_depth')},
                         {'max_gets': 200, 'max_seconds': 600, 'max_depth': 2})
        self.assertIn('Au plus 20 pages', report['limitations'][0])
        for page in report['pages']:
            if page['url'] != URL:
                proof = page['edges'][0]['evidence']
                self.assertEqual(proof['source_url'], URL)
                self.assertIsNotNone(proof['source_observation_id'])
                self.assertTrue(proof['source_observed_at'])
                self.assertEqual(proof['source_sha256'], 'fixture')
        self.assertEqual(self.store.rows('SELECT * FROM claims'), claims)
        self.assertEqual(self.store.batch(ordinary), ordinary_before)
        self.assertIn('Au plus 5 pages', path_report(self.store, ordinary)['limitations'][0])

    def test_recovery_analysis_cannot_fetch_new_links_for_an_explicitly_excluded_site(self):
        batch = create_path_check(self.store, 'all', [self.site_id])
        root = self.store.one('SELECT * FROM tasks WHERE batch_id=?', (batch,))
        observation_id = record_page(self.store, root, html_page(URL, BODY + '<a href="/contact/">Contact</a>', fetched_at=now()))
        self.assertIsNone(self.store.one('SELECT id FROM path_analyses WHERE observation_id=?', (observation_id,)))
        relation = self.store.one('SELECT id FROM relations WHERE site_id=?', (self.site_id,))
        self.store.review(relation['id'], 'rejected', 'Décision humaine conservée')
        reviews = self.store.rows('SELECT * FROM reviews')
        observations = self.store.rows('SELECT * FROM observations')
        config = self.store.batch(batch)['config']
        config['excluded_path_site_ids'] = [self.site_id]
        with self.store.transaction():
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
        collector = FakeCollector({})
        report = self.run_check(batch, collector)
        self.assertEqual(report['state'], 'complete')
        self.assertEqual(collector.calls, [])
        contact = self.store.one('SELECT state,attempts,error FROM tasks WHERE batch_id=? AND url=?', (batch, URL + 'contact/'))
        self.assertEqual(contact, {'state': 'skipped', 'attempts': 0, 'error': 'site_excluded_before_path_check'})
        self.assertIsNotNone(self.store.one('SELECT id FROM path_analyses WHERE observation_id=?', (observation_id,)))
        self.assertEqual(self.store.rows('SELECT * FROM observations'), observations)
        self.assertEqual(self.store.rows('SELECT * FROM reviews'), reviews)
        self.assertEqual(report['summary']['http_gets'], 0)

    def test_exclusion_filter_preserves_shared_allowed_task_and_legacy_tasks(self):
        _, allowed_site = additional_parent(self.store, 'https://allowed.example/')
        batch = create_path_check(self.store, 'all', [self.site_id, allowed_site])
        configured = self.store.batch(batch)
        roots_before = self.store.rows('SELECT id,state FROM tasks WHERE batch_id=? ORDER BY id', (batch,))
        self.assertEqual(_filter_excluded_path_sites(self.store, configured), 0)
        self.assertEqual(self.store.rows('SELECT id,state FROM tasks WHERE batch_id=? ORDER BY id', (batch,)), roots_before)
        root = self.store.one('SELECT * FROM tasks WHERE batch_id=? AND url=?', (batch, URL))
        with self.store.transaction():
            self.store.enqueue(batch, root['agency_id'], root['url'], 'site_page',
                               evidence={'site_id': allowed_site, 'kind': 'shared_selected_site'})
            config = configured['config']; config['excluded_path_site_ids'] = [self.site_id]
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
        self.assertEqual(_filter_excluded_path_sites(self.store, configured), 0)
        self.assertEqual(self.store.one('SELECT state FROM tasks WHERE id=?', (root['id'],))['state'], 'pending')
        from wp_public_triage.paths import _selection
        self.assertEqual(_selection(self.store, configured, root)['site_id'], allowed_site)

    def test_known_home_is_preferred_to_later_broken_service_without_inventing_a_url(self):
        agency = self.store.one('SELECT id FROM organizations')['id']
        with self.store.transaction():
            task = self.store.enqueue(self.parent, agency, URL + 'ancien-service/', 'client')
        record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)), html_page(URL + 'ancien-service/', '', status=404, fetched_at=now()))
        batch = create_path_check(self.store, 'all', [self.site_id])
        self.assertEqual(self.store.batch(batch)['config']['refresh_selections'][0]['url'], URL)

    def test_proved_www_alias_allows_descendants_without_creating_or_merging_site_ids(self):
        www = 'https://www.client.example/'
        batch = create_path_check(self.store, 'all', [self.site_id])
        collector = FakeCollector({
            URL: html_page(URL, BODY + '<a href="/contact/">Contact</a>', final_url=www,
                           redirects=[{'url': URL, 'destination': www, 'status': 301}], fetched_at=now()),
            www + 'contact/': html_page(www + 'contact/', BODY + '<a href="/service/">Service</a>', fetched_at=now()),
            www + 'service/': html_page(www + 'service/', '<h1>Page introuvable</h1>', status=404, fetched_at=now())})
        sites_before = self.store.rows('SELECT * FROM sites ORDER BY id')
        report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, www + 'contact/', www + 'service/'])
        self.assertEqual(sites_before, self.store.rows('SELECT * FROM sites ORDER BY id'))
        root_observation = report['pages'][0]['observation_id']
        for page in report['pages'][1:]:
            self.assertEqual(page['site_id'], self.site_id)
            self.assertEqual(page['edges'][0]['evidence']['scope_alias_observation_id'], root_observation)
        self.assertEqual(report['summary']['alert_sites'], 1)
        # A completed resume keeps the same proof pointer and performs no GET.
        self.run_check(batch, collector)
        self.assertEqual(len(collector.calls), 3)

    def test_received_canonical_document_is_not_fetched_again_or_charged_a_page_slot(self):
        www = 'https://www.client.example/'
        batch = create_path_check(self.store, 'all', [self.site_id], pages_per_site=3)
        collector = FakeCollector({
            URL: html_page(URL, BODY + '<a href="/">Accueil</a><a href="/contact/">Contact</a><a href="/service/">Service</a>', final_url=www,
                           redirects=[{'url': URL, 'destination': www, 'status': 301}], fetched_at=now()),
            www + 'contact/': html_page(www + 'contact/', BODY, fetched_at=now()),
            www + 'service/': html_page(www + 'service/', '<h1>Page introuvable</h1>', status=404, fetched_at=now())})
        report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, www + 'contact/', www + 'service/'])
        self.assertEqual(report['summary']['alert_sites'], 1)

    def test_received_http_to_https_root_redirect_proves_scope_without_an_implicit_alias(self):
        batch, site_id = additional_parent(self.store, 'http://legacy.example/')
        control = create_path_check(self.store, 'all', [site_id], pages_per_site=2)
        root = 'http://legacy.example/'
        final = 'https://legacy.example/'
        collector = FakeCollector({root: html_page(root, BODY + '<a href="/contact/">Contact</a>', final_url=final,
                                   redirects=[{'url': root, 'destination': final, 'status': 301}], fetched_at=now()),
                                   final + 'contact/': html_page(final + 'contact/', BODY, fetched_at=now())})
        report = self.run_check(control, collector)
        self.assertEqual(collector.calls, [root, final + 'contact/'])
        self.assertEqual(report['pages'][1]['site_id'], site_id)
        self.assertEqual(report['pages'][1]['edges'][0]['evidence']['scope_alias_observation_id'], report['pages'][0]['observation_id'])

    def test_temporary_www_redirect_does_not_expand_the_collection_scope(self):
        www = 'https://www.client.example/'
        batch = create_path_check(self.store, 'all', [self.site_id])
        collector = FakeCollector({URL: html_page(URL, BODY + '<a href="/contact/">Contact</a>', final_url=www,
                                               redirects=[{'url': URL, 'destination': www, 'status': 302}], fetched_at=now())})
        report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL])
        self.assertEqual(report['summary']['observed_pages'], 1)

    def test_local_front_reanalysis_projects_current_rule_without_reopening_queue_or_rewriting_path_history(self):
        from wp_public_triage.front import analyze_site_page_fronts, front_report
        batch = create_path_check(self.store, 'all', [self.site_id], pages_per_site=1)
        collector = FakeCollector({URL: html_page(URL, '<title>WordPress &gt; Erreur</title><p>Il y a eu une erreur critique sur ce site.</p>', fetched_at=now())})
        self.run_check(batch, collector)
        # Represent an old combined analysis that predates the French variant.
        with self.store.transaction():
            for row in self.store.rows('SELECT id,result_json FROM path_analyses'):
                result = json.loads(row['result_json'])
                result['front'].update(analyzer_version='front-2', findings=[], triage={'state': 'no_signal', 'reasons': []})
                self.store.db.execute('UPDATE path_analyses SET result_json=? WHERE id=?', (dumps(result), row['id']))
        original = self.store.rows('SELECT * FROM path_analyses')
        tasks, edges = self.store.rows('SELECT * FROM tasks'), self.store.rows('SELECT * FROM task_edges')
        client_count = front_report(self.store)['summary']['client_tasks']
        run = analyze_site_page_fronts(self.store)
        self.assertEqual(run['analyses_created'], 1)
        self.assertEqual(run['network_calls'], 0)
        report = path_report(self.store, batch)
        page = report['pages'][0]
        self.assertEqual(page['triage']['state'], 'needs_review')
        self.assertEqual(page['original_front_version'], 'front-2')
        from wp_public_triage.front_analysis import FRONT_ANALYZER_VERSION
        self.assertEqual(page['result']['front']['analyzer_version'], FRONT_ANALYZER_VERSION)
        self.assertIsNotNone(page['front_analysis_id'])
        self.assertEqual(original, self.store.rows('SELECT * FROM path_analyses'))
        self.assertEqual(tasks, self.store.rows('SELECT * FROM tasks'))
        self.assertEqual(edges, self.store.rows('SELECT * FROM task_edges'))
        self.assertEqual(front_report(self.store)['summary']['client_tasks'], client_count)
        self.assertEqual(analyze_site_page_fronts(self.store)['analyses_created'], 0)
        self.assertEqual(len(collector.calls), 1)

    def test_currently_published_previous_error_is_collected_before_normal_links_but_not_declared_without_new_response(self):
        agency_id = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (self.parent,))['agency_id']
        with self.store.transaction():
            task = self.store.enqueue(self.parent, agency_id, URL + 'realisations/', 'client')
        old_error = record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)), html_page(URL + 'realisations/', '', status=404, fetched_at=now()))
        batch = create_path_check(self.store, 'all', [self.site_id], pages_per_site=2)
        collector = FakeCollector({
            URL: html_page(URL, BODY + '<a href="/contact/">Contact</a><a href="/services/">Services</a><a href="/realisations/">Réalisations</a>', fetched_at=now()),
            URL + 'realisations/': html_page(URL + 'realisations/', BODY, fetched_at=now())})
        def prioritize(store, links):
            self.assertFalse(store.db.in_transaction)
            # The GET reservation from another connection can still acquire
            # the writer while the parent examines the observation history.
            with Store(store.path, maintenance=False) as downloader, downloader.transaction():
                self.assertTrue(downloader.db.in_transaction)
            return _prioritize_observed_errors(store, links)

        with patch('wp_public_triage.paths._prioritize_observed_errors', side_effect=prioritize):
            report = self.run_check(batch, collector)
        self.assertEqual(collector.calls, [URL, URL + 'realisations/'])
        self.assertEqual(report['summary']['alert_sites'], 0)
        proof = report['pages'][1]['edges'][0]['evidence']
        self.assertEqual(proof['selection_reason'], 'recent_observed_http_error')
        self.assertEqual(proof['previous_http_error_observation_id'], old_error)
        self.assertEqual(proof['source_url'], URL)
        self.assertEqual(proof['previous_http_error_status'], 404)

    def test_error_priority_is_cleared_by_new_success_and_never_adds_unpublished_urls(self):
        agency_id = self.store.one('SELECT agency_id FROM tasks WHERE batch_id=? LIMIT 1', (self.parent,))['agency_id']
        url = URL + 'realisations/'
        first_date = datetime.now(timezone.utc) - timedelta(seconds=2)
        for status, date in [(404, first_date), (200, first_date + timedelta(seconds=1))]:
            batch = self.store.create_batch(self.store.batch(self.parent)['config'], source='refresh')
            with self.store.transaction():
                task = self.store.enqueue(batch, agency_id, url, 'client')
            record_page(self.store, self.store.one('SELECT * FROM tasks WHERE id=?', (task,)), html_page(url, BODY, status=status, fetched_at=date.isoformat()))
        links = published_links(html_page(URL, BODY + '<a href="/contact/">Contact</a><a href="/realisations/">Réalisations</a>', fetched_at=now()))['links']
        reordered = _prioritize_observed_errors(self.store, links)
        self.assertEqual([link['url'] for link in reordered], [URL + 'contact/', url])
        self.assertTrue(all('selection_reason' not in link for link in reordered))
        self.assertEqual(_prioritize_observed_errors(self.store, []), [])

    def test_snapshot_briefing_and_export_keep_paths_separate_from_html_and_notes_attributed(self):
        from wp_public_triage.briefing import briefing_report, export_briefing
        from wp_public_triage.dashboard import snapshot, site_detail
        from wp_public_triage.exporting import export_batch
        from wp_public_triage.review import add_note
        batch = create_path_check(self.store, 'all', [self.site_id])
        self.run_check(batch)
        add_note(self.store, self.site_id, '<img src=x onerror=alert(1)>\n=untrusted', 'codex')
        with Store(self.store.path, readonly=True) as reader:
            state = snapshot(reader, 'all')
            site = next(s for s in state['sites'] if s['site_id'] == self.site_id)
            self.assertEqual(site['paths']['triage']['state'], 'needs_review')
            self.assertNotEqual(site.get('front', {}).get('triage', {}).get('state'), 'needs_review')
            detail = site_detail(reader, 'all', self.site_id)
            self.assertEqual(detail['site']['paths'], site['paths'])
            report = briefing_report(reader)
            self.assertEqual(report['summary']['with_signal'], 1)
            self.assertEqual(report['dossiers'][0]['signals'][0]['url'], URL + 'services/')
            self.assertEqual(report['dossiers'][0]['notes'][0]['actor'], 'codex')
            export_briefing(reader, self.root / 'shortlist')
            export_batch(reader, batch, self.root / 'paths')
        self.assertNotIn('<img src=x', (self.root / 'shortlist/index.html').read_text())
        self.assertIn('&lt;img', (self.root / 'shortlist/index.html').read_text())
        self.assertEqual(len(report['dossiers'][0]['agency_claims']), 1)


if __name__ == '__main__':
    unittest.main()
