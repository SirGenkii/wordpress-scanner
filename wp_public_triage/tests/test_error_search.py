"""Error queries are candidate sources, never evidence of CMS or compromise."""
from pathlib import Path
from contextlib import redirect_stdout
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import wordpress_anomaly_report
from wp_public_triage.dataforseo import DataForSEOClient, FIXED_FR_PRESET, FIXED_FR_QUERY, ProviderError
from wp_public_triage.error_search import (QUERIES, create_error_search, error_search_configuration,
                                           error_search_cost_microusd, error_search_report, error_selection, run_error_search)
from wp_public_triage.business_review import review_business
from wp_public_triage.exporting import export_batch
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_business import BusinessClient
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


URL = 'https://entreprise.example/'
SECOND = 'https://second.example/'
FATAL = '<title>Entreprise de fixture</title><meta name="generator" content="WordPress 6.8"><h1>Entreprise de fixture</h1><p>Fatal error: Uncaught Error in /var/www/wp-content/plugins/example/plugin.php on line 12</p>'
NEW_QUERY_TEXTS = {
    'undefined_variable_wp': '"Undefined variable" "wp-content"',
    'array_offset_wp': '"Trying to access array offset" "wp-content"',
    'open_stream_wp': '"Warning" "failed to open stream" "wp-content"',
}


class LiteralBusinessClient(BusinessClient):
    def submit_search(self, query, *, city, append_city=True):
        self.payload = DataForSEOClient._search_payload(query, city, 'France', 'fr', append_city=append_city)
        return super().submit_search(query, city=city)


class PresetBusinessClient(BusinessClient):
    def submit_search(self, query, *, city, append_city=True, preset=None):
        self.payload = DataForSEOClient._search_payload(query, city, 'France', 'fr', append_city=append_city, preset=preset)
        self.submissions += 1
        self.submit_reserve = self.store.one("SELECT reserved_microusd FROM api_calls WHERE operation='search_submit' ORDER BY id DESC LIMIT 1")['reserved_microusd']
        if hasattr(self, 'failure_kind'):
            raise ProviderError('fixture failed preset', indeterminate=self.failure_kind == 'indeterminate')
        return {'cost_usd': '0.003', 'task_id': 'preset-task', 'state': 'submitted'}

    def pending_tasks_ready(self):
        self.polls += 1
        return {'cost_usd': '0', 'task_ids': ['preset-task']}

    def get_search(self, task_id, *, preset=None):
        assert preset == FIXED_FR_PRESET
        self.reads += 1
        return {'cost_usd': '0', 'task_cost_usd': '0.003', 'task_id': task_id, 'state': 'done', 'items': self.items}


class ErrorSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'corpus.sqlite3')
        self.socket = patch('socket.create_connection', side_effect=AssertionError('No network in error fixtures'))
        self.socket.start()

    def tearDown(self):
        self.socket.stop()
        self.store.close()
        self.temp.cleanup()

    def run_search(self, batch, items=None, pages=None, **kwargs):
        client = kwargs.pop('client', None) or BusinessClient(items=items or [{'url': URL, 'title': 'Entreprise de fixture'}])
        collector = kwargs.pop('collector', None) or FakeCollector(pages or {URL: html_page(URL, FATAL, fetched_at=now())})
        return run_error_search(self.store, batch, client=client, collector=collector, progress=lambda _: None, **kwargs)

    def test_fixed_queries_preserve_history_and_pass_real_connector_guard(self):
        historical_suffix = ' France -wordpress.org -stackoverflow.com -github.com -forum -tutoriel -documentation'
        historical = {
            'critical_fr': '("Il y a eu une erreur critique sur ce site" OR "Une erreur critique est survenue sur ce site")' + historical_suffix,
            'database_en': '"Error establishing a database connection"' + historical_suffix,
            'fatal_wp': '"Fatal error" "wp-content"' + historical_suffix,
        }
        self.assertEqual(set(QUERIES), set(historical) | {'warning_wp', 'critical_en', 'undefined_key_wp', 'undefined_key_fr'} | set(NEW_QUERY_TEXTS))
        self.assertEqual({key: QUERIES[key] for key in historical}, historical)
        diagnostic_suffix = (' -wordpress.org -wordpress.com -stackoverflow.com -stackexchange.com -github.com'
                             ' -forum -tutoriel -documentation -tutorial -support -guide -"how to" -"comment corriger"')
        self.assertEqual(QUERIES['warning_wp'], '"Warning" "wp-content" "on line"' + diagnostic_suffix)
        self.assertEqual(QUERIES['critical_en'], '"There has been a critical error on this website"' + diagnostic_suffix)
        for key in QUERIES:
            config = error_search_configuration(key)
            self.assertEqual(len(config['queries']), 1)
            if key != FIXED_FR_PRESET:
                self.assertNotIn(':', config['queries'][0])
            options = {'append_city': config['append_city']} if 'append_city' in config else {}
            if 'search_preset' in config:
                options['preset'] = config['search_preset']
            payload = DataForSEOClient._search_payload(config['queries'][0], config['city'], 'France', 'fr', **options)
            # Country/language targeting is retained; the unchanged connector
            # also appends France to the two new query texts. It is a search bias.
            expected = config['queries'][0] + (' France' if key in {'warning_wp', 'critical_en'} else '')
            self.assertEqual(payload[0]['keyword'], expected)
            self.assertEqual((payload[0]['location_name'], payload[0]['language_code']), ('France', 'fr'))
            self.assertEqual(payload[0]['depth'], 10)
            self.assertEqual(config['max_api_calls'], 100)
            self.assertEqual(config['activity'], 'activité à qualifier')
            if key in {'warning_wp', 'critical_en'}:
                self.assertNotIn('France', config['queries'][0])
                for exclusion in ('-wordpress.org', '-stackoverflow.com', '-github.com', '-forum',
                                  '-tutoriel', '-tutorial', '-support', '-guide', '-"how to"'):
                    self.assertIn(exclusion, config['queries'][0])
            if key in {'undefined_key_wp', FIXED_FR_PRESET}:
                self.assertEqual(config['queries'], [FIXED_FR_QUERY if key == FIXED_FR_PRESET else '"Undefined array key" "wp-content"'])
                self.assertIs(config['append_city'], False)
            elif key in NEW_QUERY_TEXTS:
                self.assertIs(config['append_city'], False)
            else:
                self.assertNotIn('append_city', config)
        with self.assertRaises(ValueError):
            create_error_search(self.store, 'site:custom.example')

    def test_new_query_batches_keep_historical_configs_and_limits(self):
        old = create_error_search(self.store, 'critical_fr')
        before = self.store.batch(old)
        for key in ('warning_wp', 'critical_en', 'undefined_key_wp', 'undefined_key_fr'):
            batch = create_error_search(self.store, key, max_api_calls=1000)
            self.assertNotEqual(batch, old)
            self.assertEqual(create_error_search(self.store, key), batch)
            config = self.store.batch(batch)['config']
            self.assertEqual(config['search_mode'], 'standard')
            self.assertEqual(config['geography_policy'], 'search_scope_not_observed_location')
            self.assertEqual(config['max_api_calls'], 1000)
            self.assertEqual((config['max_businesses'], config['max_business_pages'], config['max_gets'], config['max_seconds']),
                             (10, 2, 100, 600))
        self.assertEqual(self.store.batch(old), before)
        self.assertEqual(self.store.api_totals(), {'calls': 0, 'committed_microusd': 0})

    def test_three_new_normal_presets_have_exact_payload_exclusions_and_1800_micro_total(self):
        historical = {key: create_error_search(self.store, key) for key in QUERIES if key not in NEW_QUERY_TEXTS}
        before = {key: self.store.batch(batch) for key, batch in historical.items()}
        suffix = (' -wordpress.org -wordpress.com -stackoverflow.com -stackexchange.com -github.com'
                  ' -forum -tutoriel -documentation -tutorial -support -guide -"how to" -"comment corriger"')
        self.assertEqual(sum(error_search_cost_microusd(key) for key in NEW_QUERY_TEXTS), 1800)
        for key, prefix in NEW_QUERY_TEXTS.items():
            with self.subTest(key=key):
                config = error_search_configuration(key, max_api_calls=1000)
                self.assertEqual(config['queries'], [prefix + suffix])
                self.assertIs(config['append_city'], False)
                self.assertNotIn('search_preset', config)
                self.assertNotIn(':', config['queries'][0])
                self.assertNotIn('France', config['queries'][0])
                self.assertEqual(error_search_cost_microusd(key), 600)
                self.assertEqual(config['geography_policy'], 'search_scope_not_observed_location')
                self.assertEqual((config['max_businesses'], config['max_business_pages'], config['max_gets'], config['max_seconds']), (10, 2, 100, 600))
                payload = DataForSEOClient._search_payload(config['queries'][0], config['city'], 'France', 'fr', append_city=False)
                self.assertEqual(payload[0], {'keyword': prefix + suffix, 'location_name': 'France',
                                              'language_code': 'fr', 'device': 'desktop', 'depth': 10})
                batch = create_error_search(self.store, key, max_api_calls=1000)
                self.assertEqual(create_error_search(self.store, key), batch)
        self.assertEqual({key: self.store.batch(batch) for key, batch in historical.items()}, before)
        self.assertEqual(self.store.api_totals(), {'calls': 0, 'committed_microusd': 0})

    def test_new_preset_allowlist_rejects_query_mode_and_tariff_mutation_before_api(self):
        for key in NEW_QUERY_TEXTS:
            for changes in ({'append_city': True}, {'append_city': None}, {'append_city': 0},
                            {'append_city': 'false'}, {'search_mode': 'live'},
                            {'search_preset': FIXED_FR_PRESET}, {'search_preset': None},
                            {'queries': [QUERIES[key] + ' extra']}, {'error_query_key': 'custom'}):
                with self.subTest(key=key, changes=changes):
                    batch = create_error_search(self.store, key, new=True)
                    config = {**self.store.batch(batch)['config'], **changes}
                    with self.store.transaction():
                        self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
                    client = LiteralBusinessClient()
                    with self.assertRaises(ValueError):
                        self.run_search(batch, client=client)
                    self.assertEqual((client.accounts, client.submissions), (0, 0))
        for key in ('custom', 'undefined_variable_wp site:.fr', 'open_stream_wp France'):
            with self.assertRaises(ValueError):
                create_error_search(self.store, key)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_new_normal_presets_resume_with_same_wire_keyword_and_no_second_post(self):
        for key in NEW_QUERY_TEXTS:
            with self.subTest(key=key):
                batch = create_error_search(self.store, key)
                urls = [f'https://{key.replace("_", "-")}-{number}.example/' for number in (1, 2)]
                client = LiteralBusinessClient(items=[{'url': url, 'title': 'Entreprise'} for url in urls])
                collector = FakeCollector({url: html_page(url, FATAL, fetched_at=now()) for url in urls})
                with patch.object(DataForSEOClient, '_search_payload', wraps=DataForSEOClient._search_payload) as guard:
                    self.run_search(batch, client=client, collector=collector, stop_after=1)
                    self.assertEqual(guard.call_args_list[0], guard.call_args_list[1])
                    self.assertEqual(guard.call_args.kwargs, {'append_city': False})
                self.assertEqual(self.store.batch(batch)['state'], 'paused')
                self.run_search(batch, client=client, collector=collector)
                observations = self.store.rows('SELECT * FROM observations')
                self.run_search(batch, client=client, collector=collector)
                self.assertEqual(self.store.rows('SELECT * FROM observations'), observations)
                self.assertEqual(client.payload[0]['keyword'], QUERIES[key])
                self.assertEqual(client.submissions, 1)
                self.assertEqual(collector.calls, urls)
                paid = self.store.one("SELECT reserved_microusd,actual_microusd FROM api_calls WHERE batch_id=? AND operation='search_submit'", (batch,))
                self.assertEqual(paid, {'reserved_microusd': 600, 'actual_microusd': 600})
        self.assertEqual(self.store.api_totals()['committed_microusd'], 1800)

    def test_new_normal_presets_keep_global_uncertain_reserve_and_stop_before_third_post(self):
        historical = self.store.create_batch(configuration())
        reserve, _ = self.store.reserve_api(historical, 'search', 'uncertain historic request', '0.0985')
        self.store.finish_api(reserve['id'], error='fixture unresolved cost', indeterminate=True)
        original = self.store.one('SELECT * FROM api_calls WHERE id=?', (reserve['id'],))
        states, posts = [], []
        for key in NEW_QUERY_TEXTS:
            batch = create_error_search(self.store, key, max_api_calls=1000)
            client = LiteralBusinessClient(items=[])
            states.append(self.run_search(batch, client=client)['state'])
            posts.append(client.submissions)
        self.assertEqual(states, ['complete', 'complete', 'limited'])
        self.assertEqual(posts, [1, 1, 0])
        self.assertEqual(self.store.api_totals()['committed_microusd'], 99700)
        self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?', (reserve['id'],)), original)

    def test_new_search_terms_are_not_wordpress_proof_and_qa_cannot_become_an_incident(self):
        messages = ('Undefined variable $name', 'Trying to access array offset on value of type bool',
                    'include(template.php): failed to open stream: No such file or directory')
        for key, message in zip(NEW_QUERY_TEXTS, messages):
            batch = create_error_search(self.store, key)
            pages, items = {}, []
            for has_wordpress in (False, True):
                suffix = 'wp' if has_wordpress else 'plain'
                url = f'https://{key.replace("_", "-")}-{suffix}.example/'
                body = ('<title>Entreprise de fixture</title>'
                        + ('<meta name="generator" content="WordPress 6.8">' if has_wordpress else '')
                        + '<p><b>Warning</b>: ' + message
                        + ' in <b>/srv/wp-content/themes/fixture/index.php</b> on line <b>12</b></p>')
                pages[url] = html_page(url, body, fetched_at=now())
                items.append({'url': url, 'title': 'Entreprise'})
            items.append({'url': f'https://qa-{key.replace("_", "-")}.example/questions/42/', 'title': 'Warning'})
            url = f'https://tutorial-{key.replace("_", "-")}.example/'
            tutorial = '<title>How to fix PHP errors</title><main><article><h1>Question</h1>' + body + '</article></main>'
            items.append({'url': url, 'title': 'Entreprise'})
            pages[url] = html_page(url, tutorial, fetched_at=now())
            result = self.run_search(batch, client=LiteralBusinessClient(items=items), pages=pages)
            self.assertEqual(result['summary']['targets'], 2)
            self.assertEqual(result['summary']['source_results'], 4)
            self.assertEqual(result['summary']['received_page_selection'],
                             {'public_error_candidate': 2, 'editorial_candidate': 1})
            for has_wordpress in (False, True):
                suffix = 'wp' if has_wordpress else 'plain'
                url = f'https://{key.replace("_", "-")}-{suffix}.example/'
                cms = self.store.one('SELECT a.result_json FROM technical_analyses a JOIN observations o ON o.id=a.observation_id JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?', (batch, url))
                self.assertEqual(json.loads(cms['result_json'])['cms']['state'], 'detected' if has_wordpress else 'not_observed')
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 3)
        self.assertEqual(self.store.rows('SELECT * FROM claims'), [])
        self.assertEqual(self.store.rows('SELECT * FROM relations'), [])

    def test_new_presets_leave_existing_human_business_decisions_intact(self):
        old = create_error_search(self.store, 'fatal_wp')
        first = self.run_search(old)
        target = first['business']['targets'][0]['target_id']
        review_business(self.store, target, 'rejected', 'Exclusion humaine conservée')
        reviews = self.store.rows('SELECT * FROM business_reviews')
        for key in NEW_QUERY_TEXTS:
            batch = create_error_search(self.store, key)
            self.run_search(batch, client=LiteralBusinessClient(items=[{'url': URL, 'title': 'Entreprise'}]),
                            collector=FakeCollector({}))
        self.assertEqual(self.store.rows('SELECT * FROM business_reviews'), reviews)
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)

    def test_literal_pipeline_preflight_and_submission_receive_identical_options(self):
        batch = create_error_search(self.store, 'undefined_key_wp')
        client = LiteralBusinessClient(items=[])
        with patch.object(DataForSEOClient, '_search_payload', wraps=DataForSEOClient._search_payload) as guard:
            result = self.run_search(batch, client=client)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(guard.call_args_list[0], guard.call_args_list[1])
        self.assertEqual(guard.call_args.kwargs, {'append_city': False})
        self.assertEqual(client.payload[0]['keyword'], '"Undefined array key" "wp-content"')
        self.assertEqual((client.payload[0]['location_name'], client.payload[0]['language_code']), ('France', 'fr'))
        self.assertEqual((client.accounts, client.submissions), (1, 1))
        self.assertEqual(self.store.api_totals()['committed_microusd'], 600)

    def test_literal_mode_is_required_for_only_the_new_fixed_key(self):
        for key, options in [('undefined_key_wp', {}), ('undefined_key_wp', {'append_city': True}),
                             ('undefined_key_wp', {'append_city': 0}), ('undefined_key_wp', {'append_city': 'false'}),
                             ('undefined_key_wp', {'append_city': None}), ('warning_wp', {'append_city': False}),
                             ('undefined_key_wp', {'append_city': False, 'search_mode': 'live'})]:
            with self.subTest(key=key, options=options):
                batch = create_error_search(self.store, key, new=True)
                config = self.store.batch(batch)['config']
                config.pop('append_city', None)
                config.update(options)
                with self.store.transaction():
                    self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
                client = LiteralBusinessClient()
                with self.assertRaises(ValueError):
                    self.run_search(batch, client=client)
                self.assertEqual((client.accounts, client.submissions), (0, 0))
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_failed_and_indeterminate_literal_posts_keep_reservations_and_never_retry(self):
        class FailingLiteralClient(LiteralBusinessClient):
            def submit_search(self, query, *, city, append_city=True):
                self.payload = DataForSEOClient._search_payload(query, city, 'France', 'fr', append_city=append_city)
                self.submissions += 1
                raise ProviderError('fixture failed submission', indeterminate=self.unknown)
        for unknown in (False, True):
            with self.subTest(unknown=unknown):
                batch = create_error_search(self.store, 'undefined_key_wp', new=True)
                client = FailingLiteralClient()
                client.unknown = unknown
                first = self.run_search(batch, client=client)
                ledger = self.store.rows('SELECT * FROM api_calls')
                again = self.run_search(batch, client=client)
                self.assertEqual((first['state'], again['state']), ('provider_error', 'provider_error'))
                self.assertEqual(client.submissions, 1)
                self.assertEqual(self.store.rows('SELECT * FROM api_calls'), ledger)
                call = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='search_submit'", (batch,))
                self.assertEqual(call['state'], 'indeterminate' if unknown else 'failed')
                self.assertEqual(call['reserved_microusd'], 600)
                self.assertIsNone(call['actual_microusd'])

    def test_literal_search_does_not_bypass_global_financial_cap(self):
        older = self.store.create_batch(configuration())
        call, _ = self.store.reserve_api(older, 'search', 'old uncertain search', '0.0995')
        self.store.finish_api(call['id'], error='fixture unknown cost', indeterminate=True)
        before = self.store.one('SELECT * FROM api_calls WHERE id=?', (call['id'],))
        batch = create_error_search(self.store, 'undefined_key_wp', max_api_calls=1000)
        client = LiteralBusinessClient()
        result = self.run_search(batch, client=client)
        self.assertEqual(result['state'], 'limited')
        self.assertEqual(client.submissions, 0)
        self.assertEqual(self.store.api_totals()['committed_microusd'], 99500)
        self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?', (call['id'],)), before)

    def test_fr_preset_reserves_before_post_and_uses_identical_preflight_and_wire(self):
        batch = create_error_search(self.store, FIXED_FR_PRESET)
        client = PresetBusinessClient(items=[])
        client.store = self.store
        with patch.object(DataForSEOClient, '_search_payload', wraps=DataForSEOClient._search_payload) as guard:
            result = self.run_search(batch, client=client)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(guard.call_args_list[0], guard.call_args_list[1])
        self.assertEqual(guard.call_args.kwargs, {'append_city': False, 'preset': FIXED_FR_PRESET})
        self.assertEqual(client.submit_reserve, 3000)
        self.assertEqual(client.payload[0]['keyword'], FIXED_FR_QUERY)
        self.assertEqual((client.payload[0]['location_name'], client.payload[0]['language_code']), ('France', 'fr'))
        self.assertEqual(self.store.api_totals()['committed_microusd'], 3000)
        self.assertEqual((client.submissions, client.reads), (1, 1))
        config = self.store.batch(batch)['config']
        self.assertEqual((config['max_businesses'], config['max_business_pages'], config['max_gets'], config['max_seconds']), (10, 2, 100, 600))
        self.assertEqual(config['geography_policy'], 'search_scope_not_observed_location')

    def test_fr_preset_requires_its_key_keyword_and_mode_before_any_api_call(self):
        for key, changes in [(FIXED_FR_PRESET, {'search_preset': None}),
                             (FIXED_FR_PRESET, {'append_city': True}),
                             (FIXED_FR_PRESET, {'queries': [FIXED_FR_QUERY + ' -site:github.com']}),
                             (FIXED_FR_PRESET, {'search_mode': 'live'}),
                             ('undefined_key_wp', {'search_preset': FIXED_FR_PRESET})]:
            with self.subTest(key=key, changes=changes):
                batch = create_error_search(self.store, key, new=True)
                config = self.store.batch(batch)['config']
                config.update(changes)
                with self.store.transaction():
                    self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (dumps(config), batch))
                client = PresetBusinessClient(items=[])
                client.store = self.store
                with self.assertRaises(ValueError):
                    self.run_search(batch, client=client)
                self.assertEqual((client.accounts, client.submissions), (0, 0))
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_fr_preset_failed_or_indeterminate_post_is_never_replayed(self):
        for failure in ('failed', 'indeterminate'):
            with self.subTest(failure=failure):
                batch = create_error_search(self.store, FIXED_FR_PRESET, new=True)
                client = PresetBusinessClient(items=[])
                client.store, client.failure_kind = self.store, failure
                first = self.run_search(batch, client=client)
                ledger = self.store.rows('SELECT * FROM api_calls')
                again = self.run_search(batch, client=client)
                self.assertEqual((first['state'], again['state']), ('provider_error', 'provider_error'))
                self.assertEqual(client.submissions, 1)
                self.assertEqual(client.submit_reserve, 3000)
                self.assertEqual(self.store.rows('SELECT * FROM api_calls'), ledger)
                call = self.store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='search_submit'", (batch,))
                self.assertEqual((call['state'], call['reserved_microusd']), (failure, 3000))

    def test_fr_preset_cannot_spend_two_milli_room_under_global_cap(self):
        older = self.store.create_batch(configuration())
        call, _ = self.store.reserve_api(older, 'search', 'old uncertain search', '0.098')
        self.store.finish_api(call['id'], error='fixture unknown cost', indeterminate=True)
        before = self.store.one('SELECT * FROM api_calls WHERE id=?', (call['id'],))
        batch = create_error_search(self.store, FIXED_FR_PRESET, max_api_calls=1000)
        client = PresetBusinessClient(items=[])
        client.store = self.store
        result = self.run_search(batch, client=client)
        self.assertEqual(result['state'], 'limited')
        self.assertEqual(client.submissions, 0)
        self.assertEqual(self.store.api_totals()['committed_microusd'], 98000)
        self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?', (call['id'],)), before)

    def test_source_support_tutorial_social_action_and_directory_contexts_are_excluded(self):
        for item in ({'url': 'https://wordpress.org/support/topic/error/', 'title': 'Erreur'},
                     {'url': URL + 'forum/', 'title': 'Erreur'},
                     {'url': URL, 'title': 'Comment corriger une erreur critique'},
                     {'url': URL + 'blog/erreur/', 'title': 'Erreur'},
                     {'url': 'https://facebook.com/entreprise', 'title': 'Entreprise'},
                     {'url': 'https://www.reddit.com/r/Wordpress/comments/fixture/error/', 'title': 'Errors with WordPress'},
                     {'url': 'https://help.example/knowledgebase/42/database-error', 'title': 'Database error'},
                     {'url': 'https://help.example/stati-wordpress/kak-ispravit-error.html', 'title': 'Error establishing connection'},
                     {'url': 'https://help.example/fr/fix-error-database-step-step/', 'title': 'Erreur de connexion'},
                     {'url': 'https://help.example/wordpress-kennisbank/connection/', 'title': 'Database error'},
                     {'url': 'https://help.example/connection/', 'title': 'حل مشکل اتصال'},
                     {'url': 'https://help.example/resources/how-to-fix-errors/', 'title': 'WordPress errors'},
                     {'url': 'https://help.example/resources/5-errors/', 'title': '5 Common WordPress Errors and How to Fix Them'},
                     {'url': URL + '?action=delete', 'title': 'Erreur'}):
            with self.subTest(item=item):
                self.assertNotEqual(error_selection(item), 'public_error_candidate')
        self.assertEqual(error_selection({'url': URL, 'title': 'Entreprise de fixture'}), 'public_error_candidate')

    def test_technical_files_are_excluded_but_public_html_and_php_routes_remain(self):
        excluded = {
            'wp-content/plugins/fixture/handler.php': 'technical_wordpress_url',
            'WP-CONTENT/themes/fixture/index.php': 'technical_wordpress_url',
            '%77p%2Dcontent%2fplugins%2ffixture%2fhandler.php': 'technical_wordpress_url',
            'wp-includes/fixture.php': 'technical_wordpress_url',
            'wp-json/fixture/v1': 'technical_wordpress_url',
            'wp-admin/admin-ajax.php': 'technical_wordpress_url',
            'wp-login.php': 'technical_wordpress_url',
            'xmlrpc.php': 'technical_wordpress_url',
            'error_log': 'log_file_url',
            'logs/%45RROR%5fLOG': 'log_file_url',
            'DEBUG%2eLOG?download=1': 'log_file_url',
            'trace.LOG': 'log_file_url',
            'document.PDF?download=1': 'non_html_file_url',
            'photo.avif': 'non_html_file_url',
        }
        for path, reason in excluded.items():
            with self.subTest(path=path):
                self.assertEqual(error_selection({'url': URL + path, 'title': 'Warning in wp-content on line 12'}), reason)
        for extension in ('pdf', 'png', 'jpeg', 'gif', 'webp', 'svg', 'ico', 'zip', 'gz', 'mp3', 'mp4',
                          'woff', 'woff2', 'css', 'js', 'xml', 'txt'):
            with self.subTest(extension=extension):
                self.assertEqual(error_selection({'url': URL + 'document.' + extension}), 'non_html_file_url')
        for path in ('', 'index.php', 'services/contact.html', 'm%C3%A9tier/contact.html',
                     'services/creation-php/', 'contact/?message=warning'):
            with self.subTest(path=path):
                self.assertEqual(error_selection({'url': URL + path, 'title': 'Warning in wp-content on line 12'}), 'public_error_candidate')

    def test_technical_exclusions_preserve_discoveries_and_do_not_collect_pages(self):
        batch = create_error_search(self.store, 'warning_wp')
        items = [{'url': URL + path, 'title': 'Warning in wp-content on line 12'}
                 for path in ('wp-content/plugins/fixture/handler.php', 'error_log', 'debug.log', 'document.pdf')]
        collector = FakeCollector({})
        result = self.run_search(batch, items=items, collector=collector)
        self.assertEqual(collector.calls, [])
        self.assertEqual(result['summary']['source_results'], 4)
        self.assertEqual(result['summary']['targets'], 0)
        self.assertEqual([d['url'] for d in result['discoveries']], [d['url'] for d in items])
        self.assertEqual(result['summary']['source_selection'],
                         {'technical_wordpress_url': 1, 'log_file_url': 2, 'non_html_file_url': 1})
        self.assertEqual(result['selector_version'], 'public-error-selection-2')

    def test_received_technical_redirect_is_preserved_without_promotion(self):
        batch = create_error_search(self.store, 'critical_en')
        page = html_page(URL, FATAL, fetched_at=now())
        page['final_url'] = URL + 'wp-content/plugins/fixture/handler.php'
        result = self.run_search(batch, pages={URL: page})
        self.assertEqual(result['summary']['targets'], 0)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 1)
        self.assertEqual(result['summary']['received_page_selection'], {'technical_wordpress_url': 1})
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)

    def test_real_direct_pipeline_preserves_query_and_creates_no_agency_relation(self):
        batch = create_error_search(self.store, 'fatal_wp')
        result = self.run_search(batch)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['summary']['targets'], 1)
        self.assertEqual(self.store.rows('SELECT * FROM relations'), [])
        self.assertEqual(self.store.rows('SELECT * FROM claims'), [])
        self.assertEqual(self.store.rows("SELECT * FROM organization_roles WHERE role='agency'"), [])
        self.assertEqual(result['business']['targets'][0]['activity_state'], 'unknown')
        self.assertEqual(result['business']['targets'][0]['location_state'], 'unknown')
        discovery = result['discoveries'][0]
        self.assertEqual(discovery['query'], QUERIES['fatal_wp'])
        report = wordpress_anomaly_report(self.store)
        self.assertEqual(report['summary']['count'], 1)
        self.assertEqual(report['sites'][0]['signals'][0]['url'], URL)

    def test_database_error_without_a_wordpress_proof_is_not_counted(self):
        batch = create_error_search(self.store, 'database_en')
        body = '<title>Error establishing a database connection</title><h1>Error establishing a database connection</h1>'
        self.run_search(batch, pages={URL: html_page(URL, body, fetched_at=now())})
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)

    def test_received_tutorial_is_preserved_but_not_promoted_even_if_serp_looks_like_error(self):
        batch = create_error_search(self.store)
        body = '<title>Comment corriger cette erreur critique WordPress</title><h1>Tutoriel</h1><p>Une erreur critique est survenue sur ce site.</p>'
        result = self.run_search(batch, pages={URL: html_page(URL, body, fetched_at=now())})
        self.assertEqual(result['summary']['targets'], 0)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 1)
        self.assertIn('editorial_or_support_context', result['summary']['received_page_selection'])
        self.assertEqual(wordpress_anomaly_report(self.store)['summary']['count'], 0)

    def test_generic_cli_resume_preserves_error_source_exclusions(self):
        from wp_public_triage.cli import main
        batch = create_error_search(self.store)
        client = BusinessClient(items=[{'url': URL, 'title': 'Entreprise de fixture'}])
        body = '<title>Comment corriger une erreur critique WordPress</title><h1>Tutoriel</h1>'
        collector = FakeCollector({URL: html_page(URL, body, fetched_at=now())})
        def run(store, batch_id, **kwargs):
            return run_error_search(store, batch_id, collector=collector, **kwargs)
        output = Path(self.temp.name) / 'exports'
        def isolated_export(store, batch_id, unused_output):
            return export_batch(store, batch_id, output)
        with patch('wp_public_triage.cli.load_credentials', return_value=object()), patch('wp_public_triage.cli.DataForSEOClient', return_value=client), patch('wp_public_triage.error_search.run_error_search', side_effect=run), patch('wp_public_triage.business.run_business', side_effect=AssertionError('Wrong source handler')), patch('wp_public_triage.cli.export_batch', side_effect=isolated_export), redirect_stdout(io.StringIO()):
            code = main(['--db', str(self.store.path), 'resume', batch])
        self.assertEqual(code, 0)
        self.assertEqual(self.store.rows('SELECT * FROM business_targets'), [])
        self.assertEqual(self.store.rows('SELECT * FROM claims'), [])
        self.assertEqual(len(self.store.rows('SELECT * FROM observations')), 1)
        self.assertTrue((output / 'corpus.json').is_file())

    def test_source_exclusions_do_not_trigger_get_and_all_discoveries_remain(self):
        batch = create_error_search(self.store)
        items = [{'url': 'https://wordpress.org/support/topic/example/', 'title': 'Erreur'},
                 {'url': URL, 'title': 'Comment réparer WordPress'},
                 {'url': 'https://directory.example/blog/test', 'title': 'Guide'},
                 {'url': 'https://old.reddit.com/r/Wordpress/comments/fixture/error/', 'title': 'Errors with WordPress'}]
        collector = FakeCollector({})
        result = self.run_search(batch, items=items, collector=collector)
        self.assertEqual(collector.calls, [])
        self.assertEqual(result['summary']['source_results'], 4)
        self.assertEqual(result['summary']['targets'], 0)

    def test_resume_after_one_page_does_not_submit_again_or_repeat_the_first_get(self):
        batch = create_error_search(self.store)
        client = BusinessClient(items=[{'url': URL, 'title': 'Entreprise'}, {'url': SECOND, 'title': 'Autre entreprise'}])
        collector = FakeCollector({url: html_page(url, FATAL, fetched_at=now()) for url in (URL, SECOND)})
        self.run_search(batch, client=client, collector=collector, stop_after=1)
        self.assertEqual(self.store.batch(batch)['state'], 'paused')
        self.run_search(batch, client=client, collector=collector)
        before = self.store.rows('SELECT * FROM observations')
        self.run_search(batch, client=client, collector=collector)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(collector.calls, [URL, SECOND])
        self.assertEqual(before, self.store.rows('SELECT * FROM observations'))
        self.assertEqual(create_error_search(self.store), batch)

    def test_insufficient_global_calls_reserves_no_unrecoverable_submission(self):
        older = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for number in range(97):
            call, _ = self.store.reserve_api(older, 'fixture', str(number), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        batch = create_error_search(self.store)
        client = BusinessClient()
        result = self.run_search(batch, client=client)
        self.assertEqual(result['state'], 'limited')
        self.assertEqual((client.accounts, client.submissions), (0, 0))
        self.assertEqual(self.store.api_totals()['calls'], 97)

    def test_explicit_new_error_limit_keeps_old_error_batch_configuration(self):
        old = create_error_search(self.store)
        self.assertEqual(create_error_search(self.store, max_api_calls=1000), old)
        self.assertEqual(self.store.api_call_limit(old), 100)
        new = create_error_search(self.store, 'fatal_wp', max_api_calls=1000)
        self.assertEqual(self.store.api_call_limit(new), 1000)
        self.assertEqual(self.store.batch(new)['config']['max_cost_usd'], '0.1')

    def test_indeterminate_submission_is_recorded_once_and_not_retried(self):
        batch = create_error_search(self.store)
        client = BusinessClient(failure=True)
        self.run_search(batch, client=client)
        self.run_search(batch, client=client)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM api_calls WHERE state='indeterminate'")['n'], 1)

    def test_recovery_between_observation_and_promotion_does_not_fetch_again(self):
        batch = create_error_search(self.store)
        client = BusinessClient(items=[{'url': URL, 'title': 'Entreprise'}])
        collector = FakeCollector({URL: html_page(URL, FATAL, fetched_at=now())})
        import wp_public_triage.error_search as module
        original = module._record_candidate
        def interrupt_after_observation(store, task, page):
            from wp_public_triage.pipeline import record_page
            record_page(store, {**task, 'kind': 'client'}, page)
            raise KeyboardInterrupt
        with patch('wp_public_triage.error_search._record_candidate', side_effect=interrupt_after_observation):
            with self.assertRaises(KeyboardInterrupt):
                self.run_search(batch, client=client, collector=collector)
        self.assertEqual(self.store.batch(batch)['state'], 'interrupted')
        result = self.run_search(batch, client=client, collector=collector)
        self.assertEqual(result['summary']['targets'], 1)
        self.assertEqual(collector.calls, [URL])
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM observations')['n'], 1)

    def test_report_on_readonly_store_performs_no_api_or_collection(self):
        batch = create_error_search(self.store)
        self.run_search(batch)
        with Store(self.store.path, readonly=True) as reader:
            result = error_search_report(reader, batch)
        self.assertEqual(result['summary']['targets'], 1)


if __name__ == '__main__':
    unittest.main()
