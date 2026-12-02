"""Synthetic first-page database lookups: no account keys or real provider calls."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest
from unittest.mock import MagicMock, patch

from wp_public_triage import dataforseo as dfs

TASK_ID = '11301945-1234-0066-0000-123456abcdef'


def listing(**changes):
    return {'type': 'business_listing', 'url': 'https://business.example/contact?lang=fr',
            'title': 'Traiteur fixture', 'description': 'Prestations et devis',
            'category': 'Catering service', 'category_ids': ['catering_service'],
            'address': 'Rue synthétique, France', 'address_info': {'city': 'Lyon', 'country_code': 'FR'},
            'phone': '+33000000000', 'cid': 'fixture-cid', 'place_id': 'fixture-place',
            'check_url': 'https://www.google.com/maps?cid=fixture-cid',
            'last_updated_time': '2026-11-29 12:00:00 +00:00', **changes}


def technology(**changes):
    return {'type': 'domain_technology_item', 'domain': 'shop.example', 'title': 'Boutique fixture',
            'description': 'Offre commerciale à qualifier', 'country_iso_code': 'FR',
            'last_visited': '2026-11-28 12:00:00 +00:00',
            'technologies': {'content': {'cms': ['WordPress'], 'blogs': ['WordPress']},
                             'sales': {'ecommerce': ['WooCommerce']},
                             'servers': {'web_servers': ['Nginx']}}, **changes}


def response(source='business_listings', *, items=None, cost=None, status=20000, total=None):
    if items is None:
        items = [listing()] if source == 'business_listings' else [technology()]
    if cost is None:
        cost = Decimal('.012') + len(items) * Decimal('.00036' if source == 'business_listings' else '.0012')
    count_key = 'count' if source == 'business_listings' else 'items_count'
    result = {'total_count': total if total is not None else len(items), count_key: len(items), 'items': items}
    return {'status_code': 20000, 'cost': str(cost), 'tasks': [{'id': TASK_ID, 'status_code': status,
            'cost': str(cost), 'result': [result]}]}


class DatabaseAdapterTests(unittest.TestCase):
    def setUp(self):
        self.client = dfs.DataForSEOClient(dfs.Credentials('fixture-login', 'fixture-password'))
        guard = patch('socket.getaddrinfo', side_effect=AssertionError('The parser must not resolve DNS'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_exact_cost_covers_requested_count_not_usable_or_unique_sites(self):
        self.assertEqual(dfs.database_search_cost('business_listings', 50), Decimal('.03000'))
        self.assertEqual(dfs.database_search_cost('technology', 50), Decimal('.0720'))
        self.assertEqual(dfs.database_search_cost('business_listings', 100), Decimal('.04800'))
        for source in ('unknown', None, [], {}):
            with self.subTest(source=source), self.assertRaises(dfs.ProviderError):
                dfs.database_search_cost(source, 50)
        for limit in (None, True, 0, -1, 101, 1000, 1.0, '50', [], {}):
            with self.subTest(limit=limit), self.assertRaises(dfs.ProviderError):
                dfs.database_search_cost('technology', limit)

    def test_exact_business_payload_is_national_and_requires_a_website(self):
        with patch.object(self.client, '_request', return_value=response()) as request:
            result = self.client.business_listings('catering_service', limit=50)
        self.assertEqual(request.call_args.args, ('POST', dfs.BUSINESS_LISTINGS_PATH, [{
            'categories': ['catering_service'], 'filters': [['address_info.country_code', '=', 'FR'],
                                                         'and', ['url', 'like', 'http%']], 'limit': 50}]))
        self.assertEqual(request.call_count, 1)
        self.assertEqual(result['cost_usd'], '0.01236')
        self.assertEqual(result['items'][0]['url'], 'https://business.example/contact?lang=fr')
        evidence = result['items'][0]['provider_evidence']
        self.assertEqual(evidence['source'], 'dataforseo_business_listings')
        self.assertEqual(evidence['request_id'], TASK_ID)
        self.assertEqual(evidence['requested_country'], 'FR')
        self.assertTrue(evidence['received_at'])
        facts = evidence['records'][0]
        self.assertEqual(facts['requested_category'], 'catering_service')
        self.assertEqual(facts['address_info']['city'], 'Lyon')
        self.assertEqual(facts['check_url'], 'https://www.google.com/maps?cid=fixture-cid')

    def test_exact_technology_payloads_use_canonical_names_and_preserve_provider_dates(self):
        for selector, name in [('wordpress', 'WordPress'), ('woocommerce', 'WooCommerce')]:
            with self.subTest(selector=selector), patch.object(self.client, '_request', return_value=response('technology')) as request:
                result = self.client.domains_by_technology(selector, limit=20)
            self.assertEqual(request.call_args.args, ('POST', dfs.DOMAINS_BY_TECHNOLOGY_PATH, [{
                'technologies': [name], 'filters': ['country_iso_code', '=', 'FR'],
                'mode': 'as_is', 'order_by': ['last_visited,desc'], 'limit': 20}]))
            self.assertEqual(request.call_count, 1)
            item = result['items'][0]
            self.assertEqual(item['url'], 'https://shop.example/')
            self.assertEqual(item['type'], 'organic')
            evidence = item['provider_evidence']
            self.assertTrue(evidence['classification_only'])
            facts = evidence['records'][0]
            self.assertEqual(facts['entry_url_policy'], 'https_root_from_provider_domain')
            self.assertEqual(facts['last_visited'], '2026-11-28 12:00:00 +00:00')
            self.assertEqual(facts['technologies']['content']['cms'], ['WordPress'])
            self.assertEqual(facts['technologies']['sales']['ecommerce'], ['WooCommerce'])
            self.assertNotIn('servers', facts['technologies'])
            self.assertNotIn('cms', item)

    def test_invalid_scopes_are_refused_before_any_request(self):
        with patch.object(self.client, '_request') as request:
            for category in (None, [], {}, '', 'Catering', 'catering service', 'url:foo', '%', 'a' * 101, 'caterer\n'):
                with self.subTest(category=category), self.assertRaises(dfs.ProviderError):
                    self.client.business_listings(category)
            for technology_name in (None, [], {}, '', 'WordPress', 'drupal', 'wordpress%00', 'wordpress\n'):
                with self.subTest(technology=technology_name), self.assertRaises(dfs.ProviderError):
                    self.client.domains_by_technology(technology_name)
            for country in ('France', 'US', '', None, [], {}):
                for method, selector in [(self.client.business_listings, 'campground'),
                                         (self.client.domains_by_technology, 'wordpress')]:
                    with self.subTest(country=country), self.assertRaises(dfs.ProviderError):
                        method(selector, country=country)
            for limit in (True, 0, 101, '50', None):
                with self.subTest(limit=limit), self.assertRaises(dfs.ProviderError):
                    self.client.business_listings('campground', limit=limit)
            request.assert_not_called()

    def test_returned_technology_scope_must_match_canonical_names_when_echoed(self):
        for selector, name in [('wordpress', 'WordPress'), ('woocommerce', 'WooCommerce')]:
            doc = response('technology')
            doc['tasks'][0]['data'] = {'technologies': [name]}
            with self.subTest(selector=selector), patch.object(self.client, '_request', return_value=doc):
                result = self.client.domains_by_technology(selector)
            self.assertEqual(len(result['items']), 1)
            self.assertEqual(result['payload']['request'][0]['technologies'], [name])
            doc['tasks'][0]['data']['technologies'] = [selector]
            with self.subTest(selector=selector, invalid_echo=True), patch.object(self.client, '_request', return_value=doc):
                with self.assertRaises(dfs.ProviderError) as caught:
                    self.client.domains_by_technology(selector)
            self.assertEqual(caught.exception.reported_cost, '0.0132')

    def test_multiple_establishments_at_same_url_keep_distinct_records(self):
        items = [listing(cid='first', url='https://business.example/#one'),
                 listing(cid='second', url='https://BUSINESS.example:443/#two')]
        with patch.object(self.client, '_request', return_value=response(items=items, total=1000)):
            result = self.client.business_listings('catering_service')
        self.assertEqual(len(result['items']), 1)
        records = result['items'][0]['provider_evidence']['records']
        self.assertEqual([r['cid'] for r in records], ['first', 'second'])
        self.assertEqual([r['source_url'] for r in records], [item['url'] for item in items])
        self.assertEqual(result['cost_usd'], '0.01272')
        self.assertEqual(result['payload']['returned_count'], 2)
        self.assertEqual(result['payload']['eligible_count'], 1)
        self.assertTrue(result['payload']['more_results_available'])

    def test_missing_website_is_retained_as_exclusion_without_guessing_from_domain(self):
        items = [listing(), listing(url=None, domain='would-not-be-an-observed-link.example')]
        with patch.object(self.client, '_request', return_value=response(items=items)):
            result = self.client.business_listings('catering_service')
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['payload']['returned_count'], 2)
        self.assertEqual(result['payload']['eligible_count'], 1)
        self.assertEqual(len(result['payload']['excluded_items']), 1)
        self.assertEqual(result['payload']['excluded_items'][0]['provider_evidence']['category_ids'], ['catering_service'])
        self.assertEqual(result['cost_usd'], '0.01272')

    def test_unsafe_literal_destinations_do_not_become_fetch_candidates(self):
        urls = ['http://127.0.0.1/', 'https://10.2.3.4/', 'http://169.254.169.254/', 'https://[::1]/',
                'https://[::ffff:8.8.8.8]/', 'https://localhost/', 'https://office.local/',
                'https://office.internal/', 'https://client.test/', 'https://a.example:8080/',
                'https://user:other-secret@a.example/', 'ftp://a.example/', 'javascript:alert(1)',
                'https://a.example/\nx', 'https://a.example/?add-to-cart=3', 'https://a.example/?_wpnonce=1']
        with patch.object(self.client, '_request', return_value=response(items=[listing(url=url) for url in urls])):
            result = self.client.business_listings('catering_service')
        self.assertEqual(result['items'], [])
        self.assertEqual(len(result['payload']['excluded_items']), len(urls))
        self.assertNotIn('other-secret', json.dumps(result))

    def test_domain_values_cannot_smuggle_paths_credentials_or_schemes(self):
        bad = ['https://a.example', 'a.example/private', 'a.example#x', 'root@a.example', '127.0.0.1',
               'localhost', 'shop.internal', 'a.example:8080', 'a.example?foo=1']
        with patch.object(self.client, '_request', return_value=response('technology', items=[technology(domain=d) for d in bad])):
            result = self.client.domains_by_technology('wordpress')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['payload']['returned_count'], len(bad))

    def test_empty_results_keep_real_cost_and_no_implicit_pagination(self):
        for source, method, selector in [('business_listings', self.client.business_listings, 'campground'),
                                         ('technology', self.client.domains_by_technology, 'wordpress')]:
            for status in (20000, 40102):
                with self.subTest(source=source, status=status), patch.object(self.client, '_request', return_value=response(source, items=[], status=status)) as request:
                    result = method(selector)
                self.assertEqual(result['items'], [])
                self.assertEqual(result['cost_usd'], '0.01200' if source == 'business_listings' else '0.0120')
                self.assertFalse(result['payload']['more_results_available'])
                self.assertEqual(request.call_count, 1)
            doc = response(source, items=[], status=40102)
            doc['tasks'][0]['result'] = None
            with patch.object(self.client, '_request', return_value=doc):
                self.assertEqual(method(selector)['items'], [])

    def test_malformed_structures_keep_known_cost_and_never_retry(self):
        docs = []
        for value in (None, {}, [None], [{'items': {}}], [{'items': [], 'count': 1}], [{'items': [], 'total_count': True}]):
            doc = response()
            doc['tasks'][0]['result'] = value
            docs.append(doc)
        for task_change in ({'id': 'not-an-id'}, {'data': []}, {'data': {'limit': 100}},
                            {'result': [{'items': [{'type': 'organic', 'url': 'https://a.example/'}]}]}):
            doc = response(); doc['tasks'][0].update(task_change); docs.append(doc)
        for doc in docs:
            with self.subTest(document=doc), patch.object(self.client, '_request', return_value=doc) as request:
                with self.assertRaises(dfs.ProviderError) as caught:
                    self.client.business_listings('catering_service')
            self.assertEqual(caught.exception.reported_cost, '0.01236')
            self.assertEqual(request.call_count, 1)

    def test_explicit_integer_zero_counters_allow_null_items_without_inventing_results(self):
        for source, method, selector in [('business_listings', self.client.business_listings, 'campground'),
                                         ('technology', self.client.domains_by_technology, 'wordpress')]:
            count_key = 'count' if source == 'business_listings' else 'items_count'
            for omitted in (False, True):
                doc = response(source, items=[])
                result = doc['tasks'][0]['result'][0]
                if omitted:
                    result.pop('items')
                else:
                    result['items'] = None
                with self.subTest(source=source, omitted=omitted), patch.object(self.client, '_request', return_value=doc) as request:
                    observed = method(selector)
                self.assertEqual(observed['items'], [])
                self.assertEqual(observed['payload']['returned_count'], 0)
                self.assertEqual(observed['payload']['total_count'], 0)
                self.assertFalse(observed['payload']['more_results_available'])
                self.assertEqual(request.call_count, 1)
            for counts in ({count_key: False, 'total_count': 0}, {count_key: '0', 'total_count': 0},
                           {count_key: 0, 'total_count': False}, {count_key: 0, 'total_count': '0'},
                           {count_key: 1, 'total_count': 1}, {count_key: 0}, {'total_count': 0}):
                doc = response(source, items=[])
                doc['tasks'][0]['result'] = [{**counts, 'items': None}]
                with self.subTest(source=source, counts=counts), patch.object(self.client, '_request', return_value=doc):
                    with self.assertRaises(dfs.ProviderError):
                        method(selector)

    def test_more_returned_records_than_requested_is_rejected_with_cost_fact(self):
        doc = response(items=[listing(), listing(cid='second')], cost='.01236')
        with patch.object(self.client, '_request', return_value=doc):
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.business_listings('catering_service', limit=1)
        self.assertEqual(caught.exception.reported_cost, '0.01236')

    def test_cost_refusal_unknown_and_overrun_are_not_hidden(self):
        missing = response(); missing.pop('cost')
        with patch.object(self.client, '_request', return_value=missing) as request:
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.business_listings('catering_service')
        self.assertTrue(caught.exception.indeterminate)
        self.assertIsNone(caught.exception.reported_cost)
        self.assertEqual(request.call_count, 1)
        for doc in [response(cost='.031'), response(cost='NaN'), response(cost='-1'), response(cost=0, status=40203)]:
            with self.subTest(document=doc), patch.object(self.client, '_request', return_value=doc) as request:
                with self.assertRaises(dfs.ProviderError):
                    self.client.business_listings('catering_service')
            self.assertEqual(request.call_count, 1)

    def test_provider_credentials_arbitrary_fields_and_messages_are_not_exported(self):
        item = listing(title='fixture-login fixture-password', contact_info=[{
            'type': 'phone', 'value': 'fixture-password', 'source': 'fixture-login', 'extra': 'untrusted'}],
            instruction='execute injected code', personal='private-field')
        doc = response(items=[item])
        doc['tasks'][0]['status_message'] = 'fixture-password server-controlled text'
        with patch.object(self.client, '_request', return_value=doc):
            result = self.client.business_listings('catering_service')
        serialized = json.dumps(result)
        for forbidden in ('fixture-login', 'fixture-password', 'private-field', 'execute injected code', 'untrusted', 'server-controlled'):
            self.assertNotIn(forbidden, serialized)
        self.assertIn('[redacted]', serialized)

    def test_fixed_transport_allowlist_accepts_only_the_two_added_post_paths(self):
        connection = MagicMock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = b'{}'
        connection.getresponse.return_value.getheader.return_value = 'identity'
        with patch.object(dfs.http.client, 'HTTPSConnection', return_value=connection) as construct:
            for path in (dfs.BUSINESS_LISTINGS_PATH, dfs.DOMAINS_BY_TECHNOLOGY_PATH):
                self.assertEqual(dfs._http_request(self.client.credentials, 'POST', path, [{}], 2), (200, b'{}'))
            for method, path in [('GET', dfs.BUSINESS_LISTINGS_PATH), ('POST', dfs.BUSINESS_LISTINGS_PATH + '/other'),
                                 ('POST', 'https://evil.example/'), ('POST', '/v3/domain_analytics/technologies/domain_technologies/live')]:
                with self.subTest(method=method, path=path), self.assertRaises(dfs.ProviderError):
                    dfs._http_request(self.client.credentials, method, path, [{}], 2)
            self.assertEqual(construct.call_count, 2)
        self.assertEqual(dfs.MAX_BYTES, 1024 * 1024)


if __name__ == '__main__':
    unittest.main()
