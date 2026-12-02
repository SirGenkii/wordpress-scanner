"""Hunt manifests preserve child budgets, API limits and conservative stops."""
from copy import deepcopy
import json
import io
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from wp_public_triage.hunt import _begin_next, _load, _save, amend_api_call_limit, amend_business_cells, create_hunt, enable_path_expansion, hunt_report, prioritize_agency_sources, prioritize_error_queries, run_hunt
from wp_public_triage.path_expansion import NoExpansionCandidates
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store


class HuntTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'corpus.sqlite3')
        self.inventory = {'summary': {'count': 0}, 'sites': [], 'unchecked_wordpress_site_ids': []}
        self.created = []
        self.runs = []
        self.children = {}
        self.backend = types.ModuleType('wp_public_triage.anomaly_campaign')
        self.backend.wordpress_anomaly_report = lambda store: deepcopy(self.inventory)
        def create(store, site_ids, limit, pages_per_site):
            child = 'check-' + str(len(self.created) + 1)
            self.created.append((child, list(site_ids), limit, pages_per_site))
            self.children[child] = {'state': 'paused'}
            return child
        def run(store, child, **kwargs):
            self.runs.append(child)
            self.children[child]['state'] = 'complete'
            self.inventory['unchecked_wordpress_site_ids'] = []
            return self.children[child]
        self.backend.create_anomaly_campaign = create
        self.backend.run_anomaly_campaign = run
        self.backend.anomaly_campaign_report = lambda store, child: dict(self.children[child])
        self.modules = patch.dict(sys.modules, {'wp_public_triage.anomaly_campaign': self.backend})
        self.modules.start()
        self.network = patch('socket.create_connection', side_effect=AssertionError('No network in hunt fixtures'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.modules.stop()
        self.store.close()
        self.temp.cleanup()

    def run_hunt(self, hunt, **kwargs):
        return run_hunt(self.store, hunt, progress=lambda _: None, **kwargs)

    def test_target_reached_without_allocating_any_child_and_read_only_report(self):
        self.inventory.update(summary={'count': 1}, sites=[{'site_id': 3}])
        hunt = create_hunt(self.store, error_queries=(), cities=[], target=1)
        result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'target_reached')
        self.assertEqual(result['sites'], [{'site_id': 3}])
        self.assertEqual(self.created, [])
        with Store(self.store.path, readonly=True) as reader:
            self.assertEqual(hunt_report(reader, hunt)['state'], 'target_reached')
        self.run_hunt(hunt)
        self.assertEqual(self.store.rows('SELECT * FROM batches'), [])

    def test_interrupted_child_is_reused_after_reopening_store(self):
        self.inventory['unchecked_wordpress_site_ids'] = [1, 2]
        hunt = create_hunt(self.store, error_queries=(), cities=[], pages_per_site=2)
        normal = self.backend.run_anomaly_campaign
        self.backend.run_anomaly_campaign = lambda *a, **kw: (_ for _ in ()).throw(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.run_hunt(hunt)
        report = hunt_report(self.store, hunt)
        self.assertEqual(report['state'], 'interrupted')
        self.assertEqual(report['current']['id'], 'check-1')
        self.backend.run_anomaly_campaign = normal
        self.store.close()
        self.store = Store(Path(self.temp.name) / 'corpus.sqlite3')
        result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'plan_exhausted')
        self.assertEqual(self.created, [('check-1', [1, 2], 100, 2)])
        self.assertEqual(self.runs, ['check-1'])
        self.assertEqual(len(result['actions']), 1)

    def test_paused_check_keeps_the_same_manifest_and_does_not_allocate_another_budget(self):
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        hunt = create_hunt(self.store, error_queries=(), cities=[])
        def paused(store, child, **kwargs):
            self.runs.append(child)
        self.backend.run_anomaly_campaign = paused
        self.run_hunt(hunt, stop_after_steps=1)
        self.run_hunt(hunt, stop_after_steps=1)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(self.runs, ['check-1', 'check-1'])
        self.assertEqual(hunt_report(self.store, hunt)['current']['id'], 'check-1')

    def test_missing_access_keeps_same_search_batch_pending(self):
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes', 'Rennes'])
        result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'access_missing')
        child = result['current']['id']
        again = self.run_hunt(hunt)
        self.assertEqual(again['current']['id'], child)
        self.assertEqual(len(self.store.rows('SELECT * FROM batches')), 1)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_error_priority_preserves_existing_child_and_amendment_is_idempotent(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=[])
        value = _load(self.store, hunt)
        value['current'] = {'kind': 'grow', 'id': 'committed-child'}
        _save(self.store, value)
        prioritize_error_queries(self.store, hunt)
        after = _load(self.store, hunt)
        self.assertEqual(after['current'], value['current'])
        self.assertEqual(after['growth_sources'], value['growth_sources'])
        self.assertEqual(after['remaining_error_queries'], value['remaining_error_queries'])
        self.assertFalse(prioritize_error_queries(self.store, hunt))
        self.assertEqual(_load(self.store, hunt), after)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_agency_priority_amendment_is_idempotent_preserving_all_existing_work(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Lille'], error_queries=['warning_wp'])
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        value = _load(self.store, hunt)
        value.update(current={'kind': 'expand', 'id': 'committed-child'}, elapsed_seconds=321,
                     path_expansion_batches_created=53, next_business_due_expansion_count=55,
                     actions=[{'kind': 'expand', 'id': 'previous-child', 'state': 'limited'}])
        _save(self.store, value)
        call, _ = self.store.reserve_api(parent, 'search_submit', 'unknown fixture', '0.0006')
        self.store.finish_api(call['id'], error='uncertain fixture', indeterminate=True)
        batches, ledger = self.store.rows('SELECT * FROM batches'), self.store.rows('SELECT * FROM api_calls')
        self.assertTrue(prioritize_agency_sources(self.store, hunt))
        after = _load(self.store, hunt)
        self.assertIs(after['config']['prioritize_agency_sources'], True)
        self.assertEqual({k: v for k, v in after['config'].items() if k != 'prioritize_agency_sources'}, value['config'])
        for key in value.keys() - {'config', 'updated_at', 'plan_amendments'}:
            self.assertEqual(after[key], value[key], key)
        self.assertEqual(after['plan_amendments'][:-1], value['plan_amendments'])
        self.assertEqual(after['plan_amendments'][-1]['kind'], 'prioritize_planned_agency_sources')
        self.assertFalse(prioritize_agency_sources(self.store, hunt))
        self.assertEqual(_load(self.store, hunt), after)
        self.assertEqual(self.store.rows('SELECT * FROM batches'), batches)
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), ledger)
        for invalid in (None, 0, 1, 'true'):
            bad = deepcopy(after)
            bad['config']['prioritize_agency_sources'] = invalid
            _save(self.store, bad)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _load(self.store, hunt)

    def test_agency_priority_follows_wp_and_priority_errors_then_grows_and_searches(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Lille', 'Strasbourg', 'Dijon', 'Tours'],
                           error_queries=['undefined_key_wp'])
        amend_api_call_limit(self.store, hunt, 1000, reason='Continuation de la chasse')
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        prioritize_error_queries(self.store, hunt)
        prioritize_agency_sources(self.store, hunt)
        value = _load(self.store, hunt)
        value['growth_sources'][0]['rounds_left'] = 1
        value['path_expansion_batches_created'] = 53
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        with patch('wp_public_triage.hunt._begin_business_cell', side_effect=AssertionError('Agency work first')), \
             patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=AssertionError('Agency work first')), \
             patch('wp_public_triage.hunt.create_growth', return_value='growth-child') as growth:
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'check')
            self.inventory['unchecked_wordpress_site_ids'] = []
            value['current'] = None
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'error_search')
            growth.assert_not_called()
            value['current'] = None
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'grow')
            self.assertEqual(value['growth_sources'][0]['rounds_left'], 1)
            value['current'] = None
            value['growth_sources'][0]['rounds_left'] = 0
            _begin_next(self.store, value, self.inventory)
        growth.assert_called_once_with(self.store, parent, entry_policy='proven_reference_urls',
                                       completion_policy='stop_at_client_quota', client_quota=40)
        self.assertEqual(value['current']['kind'], 'search')
        self.assertEqual(value['current']['cities'], ['Lille', 'Strasbourg', 'Dijon'])
        self.assertEqual(value['remaining_cities'], ['Tours'])
        self.assertEqual(self.store.api_call_limit(value['current']['id']), 1000)
        self.assertEqual(value['remaining_business_cells'], [{'city': 'Lyon', 'activity': 'plombier'}])
        self.assertEqual(value['next_business_due_expansion_count'], 0)
        self.assertEqual(value['path_expansion_batches_created'], 53)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_absent_agency_priority_keeps_business_and_expansion_before_agencies(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Lille'], error_queries=())
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        value = _load(self.store, hunt)
        self.assertNotIn('prioritize_agency_sources', value['config'])
        with patch('wp_public_triage.hunt.create_growth', side_effect=AssertionError('Original order retained')):
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'business_search')
            value['current'] = None
            with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kw: self.expansion_child(kw['owner'])):
                _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'expand')
        self.assertEqual(value['remaining_cities'], ['Lille'])
        self.assertEqual(value['growth_sources'][0]['rounds_left'], 3)

    def test_agency_priority_api_blockers_keep_free_growth_then_expansion(self):
        for blocker in ('api_unavailable', 'calls', 'money'):
            with self.subTest(blocker=blocker):
                parent = self.store.create_batch(configuration(), source='import')
                hunt = create_hunt(self.store, growth_parents=[parent], cities=['Lille'], error_queries=())
                enable_path_expansion(self.store, hunt)
                amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
                prioritize_agency_sources(self.store, hunt)
                value = _load(self.store, hunt)
                if blocker == 'api_unavailable':
                    value['api_state'] = 'api_unavailable'
                totals = {'calls': 97 if blocker == 'calls' else 0,
                          'committed_microusd': 99500 if blocker == 'money' else 0}
                with patch.object(self.store, 'api_totals', return_value=totals), \
                     patch('wp_public_triage.hunt.create_growth', return_value='free-growth-child'), \
                     patch('wp_public_triage.hunt.campaign_configuration', side_effect=AssertionError('No API child')), \
                     patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kw: self.expansion_child(kw['owner'])):
                    _begin_next(self.store, value, self.inventory)
                    self.assertEqual(value['current']['kind'], 'grow')
                    value['current'] = None
                    value['growth_sources'][0]['rounds_left'] = 0
                    _begin_next(self.store, value, self.inventory)
                self.assertEqual(value['current']['kind'], 'expand')
                self.assertEqual(value['remaining_cities'], ['Lille'])
                self.assertEqual(value['remaining_business_cells'], [{'city': 'Lyon', 'activity': 'plombier'}])
                self.assertEqual(value['api_state'], 'api_unavailable' if blocker == 'api_unavailable' else None)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_prioritized_agency_campaign_adopts_final_batch_with_original_cap_and_timer(self):
        from wp_public_triage.campaigns import campaign_configuration
        old = self.store.create_batch(campaign_configuration(['Lille', 'Dijon', 'Tours'], max_api_calls=20))
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='complete',elapsed_seconds=123 WHERE id=?", (old,))
        before = self.store.batch(old)
        hunt = create_hunt(self.store, cities=['Tours', 'Lille', 'Dijon'], error_queries=())
        amend_api_call_limit(self.store, hunt, 1000, reason='Continuation de la chasse')
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        prioritize_agency_sources(self.store, hunt)
        with patch('wp_public_triage.hunt.run_campaign', side_effect=AssertionError('Final batch stays read only')), \
             patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=AssertionError('Agency first')):
            result = self.run_hunt(hunt, stop_after_steps=1)
        self.assertEqual(result['actions'][0]['id'], old)
        self.assertTrue(result['actions'][0]['adopted_existing'])
        self.assertEqual(result['remaining_cities'], [])
        self.assertEqual(result['remaining_business_cells'], [{'city': 'Lyon', 'activity': 'plombier'}])
        self.assertEqual(result['path_expansion_batches_created'], 0)
        self.assertEqual(self.store.batch(old), before)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_api_limit_amendment_preserves_committed_children_quotas_and_ledgers(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Nantes'])
        value = _load(self.store, hunt)
        value.update(current={'kind': 'grow', 'id': parent, 'source_id': 'source-0'}, elapsed_seconds=123)
        _save(self.store, value)
        before_batches = self.store.rows('SELECT * FROM batches')
        self.assertTrue(amend_api_call_limit(self.store, hunt, 1000, reason='Continuation explicite utilisateur'))
        after = _load(self.store, hunt)
        self.assertEqual(after['config']['max_api_calls'], 1000)
        for key in ('current', 'growth_sources', 'remaining_cities', 'remaining_error_queries', 'elapsed_seconds', 'actions'):
            self.assertEqual(after[key], value[key])
        self.assertEqual(after['config']['max_cost_usd'], value['config']['max_cost_usd'])
        self.assertEqual(self.store.rows('SELECT * FROM batches'), before_batches)
        self.assertFalse(amend_api_call_limit(self.store, hunt, 1000, reason='Répétition'))
        self.assertEqual(_load(self.store, hunt), after)
        self.assertEqual(len(after['plan_amendments']), 1)
        self.assertEqual(after['plan_amendments'][0]['from'], 100)
        self.assertEqual(self.store.api_totals()['calls'], 0)
        for invalid in (1001, 99, True, 0):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                amend_api_call_limit(self.store, hunt, invalid, reason='test')

    def test_amended_hunt_continues_after_99_calls_without_resetting_unknown_reserve(self):
        import time
        from wp_public_triage.dataforseo import ProviderError
        from wp_public_triage.pipeline import _api_operation
        from wp_public_triage.storage import BudgetExceeded
        pilot = self.store.create_batch(configuration())
        unknown, _ = self.store.reserve_api(pilot, 'search_submit', 'uncertain', '0.004')
        self.store.finish_api(unknown['id'], error='indeterminate fixture', indeterminate=True)
        older = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for number in range(98):
            call, _ = self.store.reserve_api(older, 'fixture', str(number), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        before = self.store.rows('SELECT * FROM api_calls')
        hunt = create_hunt(self.store, cities=['Nantes'], error_queries=())
        amend_api_call_limit(self.store, hunt, 1000, reason='Objectif 50 ou panne réelle')
        value = _load(self.store, hunt)
        _begin_next(self.store, value, self.inventory)
        new = value['current']['id']
        self.assertEqual(self.store.api_call_limit(new), 1000)
        self.assertEqual(self.store.api_call_limit(older), 100)
        self.assertEqual(self.store.api_call_limit(pilot), 20)
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), before)
        call, _ = self.store.reserve_api(new, 'search_submit', 'new', '0.0006')
        self.store.finish_api(call['id'], result={'cost_usd': '0.0006'})
        self.store.reserve_api(new, 'fixture', 'after100', '0')
        self.assertEqual(self.store.api_totals()['calls'], 101)
        self.assertEqual(self.store.api_totals()['committed_microusd'], 4600)
        with self.assertRaises(ProviderError):
            _api_operation(self.store, pilot, object(), 'search_submit', 'uncertain', time.monotonic() + 30)
        self.assertEqual(self.store.one('SELECT state FROM api_calls WHERE id=?', (unknown['id'],))['state'], 'indeterminate')
        self.store.reserve_api(new, 'fixture', 'rest_of_budget', '0.0954')
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(new, 'search_submit', 'over_money_cap', '0.0006')

    def test_limit_amendment_clears_only_its_local_stop_and_new_errors_inherit_limit(self):
        for stopped in ('api_call_limit', 'api_unavailable', 'budget_limited'):
            with self.subTest(stopped=stopped):
                hunt = create_hunt(self.store, cities=[], error_queries=['fatal_wp'])
                value = _load(self.store, hunt)
                value.update(state=stopped, api_state=stopped, stop_reason='fixture')
                _save(self.store, value)
                amend_api_call_limit(self.store, hunt, 1000, reason='Continuation demandée')
                after = _load(self.store, hunt)
                if stopped == 'api_call_limit':
                    self.assertIsNone(after['api_state'])
                    self.assertEqual(after['state'], 'interrupted')
                    _begin_next(self.store, after, self.inventory)
                    self.assertEqual(self.store.api_call_limit(after['current']['id']), 1000)
                else:
                    self.assertEqual(after['state'], stopped)
                    self.assertEqual(after['api_state'], stopped)

    def test_inventory_publisher_receives_existing_checkpoints_and_never_runs_on_report(self):
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        hunt = create_hunt(self.store, cities=[], error_queries=())
        publications = []
        result = self.run_hunt(hunt, inventory_publisher=lambda report: publications.append(deepcopy(report)))
        self.assertEqual(publications[0]['unchecked_wordpress_site_ids'], [1])
        self.assertEqual(publications[-1]['unchecked_wordpress_site_ids'], [])
        self.assertEqual(result['last_inventory_summary'], publications[-1]['summary'])
        before = deepcopy(publications)
        hunt_report(self.store, hunt)
        self.assertEqual(publications, before)
        self.assertEqual(result['last_inventory_export']['state'], 'done')

    def test_inventory_export_failure_is_visible_and_does_not_abort_collection(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        messages = []
        def failed(report):
            raise OSError('disque de fixture plein')
        result = run_hunt(self.store, hunt, progress=messages.append, inventory_publisher=failed)
        self.assertEqual(result['state'], 'plan_exhausted')
        self.assertEqual(result['last_inventory_export']['state'], 'failed')
        self.assertIn('disque de fixture plein', result['last_inventory_export']['error'])
        self.assertTrue(any('Export du rapport impossible' in message for message in messages))

    def expansion_child(self, owner):
        return self.store.create_batch({**configuration(), 'max_seconds': 600, 'max_gets': 200,
                                       'expansion_owner': owner}, source='path_check')

    def test_enable_expansion_is_idempotent_and_preserves_current_work_and_limits(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Nantes'])
        value = _load(self.store, hunt)
        value.update(current={'kind': 'grow', 'id': parent}, elapsed_seconds=321)
        _save(self.store, value)
        batches = self.store.rows('SELECT * FROM batches')
        self.assertTrue(enable_path_expansion(self.store, hunt))
        after = _load(self.store, hunt)
        self.assertEqual(after['config']['path_expansion'], {'owner': 'hunt:' + hunt, 'max_batches': 400, 'pages_per_site': 5})
        for key in ('current', 'growth_sources', 'remaining_cities', 'remaining_error_queries', 'elapsed_seconds', 'actions'):
            self.assertEqual(after[key], value[key])
        self.assertEqual(after['config']['max_api_calls'], value['config']['max_api_calls'])
        self.assertEqual(after['config']['max_cost_usd'], value['config']['max_cost_usd'])
        after['path_expansion_batches_created'] = 3
        _save(self.store, after)
        saved = _load(self.store, hunt)
        self.assertFalse(enable_path_expansion(self.store, hunt))
        self.assertEqual(_load(self.store, hunt), saved)
        self.assertEqual(self.store.rows('SELECT * FROM batches'), batches)
        self.assertEqual(len(after['plan_amendments']), 1)
        for kwargs in ({'max_batches': 401}, {'max_batches': True}, {'pages_per_site': 21}, {'pages_per_site': 4}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                enable_path_expansion(self.store, hunt, **kwargs)

    def test_expansion_runs_after_unchecked_sites_before_growth_or_new_api(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=['Nantes'])
        enable_path_expansion(self.store, hunt)
        value = _load(self.store, hunt)
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kwargs: self.expansion_child(kwargs['owner'])) as create:
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'check')
            create.assert_not_called()
            self.inventory['unchecked_wordpress_site_ids'] = []
            value['current'] = None
            with patch('wp_public_triage.hunt.create_growth', side_effect=AssertionError('Expansion first')):
                _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'expand')
        self.assertEqual(value['path_expansion_batches_created'], 1)
        self.assertEqual(create.call_args.kwargs['inventory'], self.inventory)
        self.assertEqual(create.call_args.kwargs['owner'], 'hunt:' + hunt)
        self.assertEqual(create.call_args.kwargs['pages_per_site'], 5)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_interrupted_expansion_resumes_same_child_without_an_extra_quota(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt, max_batches=2)
        children = []
        runs = []
        def create(store, **kwargs):
            child = self.expansion_child(kwargs['owner'])
            children.append(child)
            return child
        def run(store, child, **kwargs):
            runs.append(child)
            if len(runs) == 1:
                raise KeyboardInterrupt
            with store.transaction():
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (child,))
            return {'state': 'complete'}
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=create), patch('wp_public_triage.path_expansion.run_path_expansion', side_effect=run):
            with self.assertRaises(KeyboardInterrupt):
                self.run_hunt(hunt, stop_after_steps=1)
            interrupted = _load(self.store, hunt)
            before = self.store.batch(children[0])['config']
            result = self.run_hunt(hunt, stop_after_steps=1)
        self.assertEqual(len(children), 1)
        self.assertEqual(runs, [children[0], children[0]])
        self.assertEqual(interrupted['current'], {'kind': 'expand', 'id': children[0]})
        self.assertEqual(result['path_expansion_batches_created'], 1)
        self.assertEqual(self.store.batch(children[0])['config'], before)
        self.assertEqual([action['kind'] for action in result['actions']], ['expand'])

    def test_limited_expansion_child_is_not_replaced_after_its_finite_phase_limit(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt, max_batches=1)
        children = []
        def create(store, **kwargs):
            child = self.expansion_child(kwargs['owner'])
            children.append(child)
            return child
        def run(store, child, **kwargs):
            with store.transaction():
                store.db.execute("UPDATE batches SET state='limited',elapsed_seconds=600 WHERE id=?", (child,))
            return {'state': 'limited'}
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=create), patch('wp_public_triage.path_expansion.run_path_expansion', side_effect=run):
            self.run_hunt(hunt, stop_after_steps=1)
            result = self.run_hunt(hunt)
        self.assertEqual(len(children), 1)
        self.assertEqual(result['state'], 'plan_exhausted')
        self.assertEqual(result['path_expansion_batches_created'], 1)
        self.assertEqual(self.store.batch(children[0])['elapsed_seconds'], 600)

    def test_expansion_remains_free_after_real_api_stop_and_99_historical_calls(self):
        old = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for number in range(99):
            call, _ = self.store.reserve_api(old, 'fixture', str(number), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        hunt = create_hunt(self.store, cities=['Nantes'], error_queries=())
        enable_path_expansion(self.store, hunt, max_batches=1)
        value = _load(self.store, hunt)
        value.update(state='api_unavailable', api_state='api_unavailable')
        _save(self.store, value)
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kwargs: self.expansion_child(kwargs['owner'])), patch('wp_public_triage.path_expansion.run_path_expansion', return_value={'state': 'complete'}), patch('wp_public_triage.hunt.run_campaign', side_effect=AssertionError('No API retry')):
            result = self.run_hunt(hunt, client=object(), stop_after_steps=1)
            self.assertEqual(result['actions'][0]['kind'], 'expand')
            self.assertEqual(result['api_state'], 'api_unavailable')
            self.assertEqual(self.run_hunt(hunt)['state'], 'api_unavailable')
        self.assertEqual(self.store.api_totals()['calls'], 99)

    def test_no_expansion_backlog_advances_existing_plan_without_new_phase_quota(self):
        hunt = create_hunt(self.store, cities=['Nantes'], error_queries=())
        enable_path_expansion(self.store, hunt)
        value = _load(self.store, hunt)
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=NoExpansionCandidates):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'search')
        self.assertEqual(value['path_expansion_batches_created'], 0)

    def test_business_cell_amendment_is_idempotent_and_keeps_current_work_and_cadence(self):
        hunt = create_hunt(self.store, cities=['Nantes'], error_queries=())
        enable_path_expansion(self.store, hunt)
        value = _load(self.store, hunt)
        value.update(current={'kind': 'expand', 'id': 'committed-child'}, elapsed_seconds=321, path_expansion_batches_created=13)
        _save(self.store, value)
        cells = [{'city': ' Lyon ', 'activity': 'plombier '}, {'city': 'Paris', 'activity': 'restaurant'}, ('lyon', 'PLOMBIER')]
        added = amend_business_cells(self.store, hunt, cells)
        self.assertEqual(added, [{'city': 'Lyon', 'activity': 'plombier'}, {'city': 'Paris', 'activity': 'restaurant'}])
        after = _load(self.store, hunt)
        self.assertEqual(after['next_business_due_expansion_count'], 13)
        self.assertEqual(after['remaining_business_cells'], added)
        for key in ('current', 'actions', 'elapsed_seconds', 'growth_sources', 'remaining_cities', 'path_expansion_batches_created'):
            self.assertEqual(after[key], value[key])
        self.assertEqual(amend_business_cells(self.store, hunt, cells), [])
        self.assertEqual(_load(self.store, hunt), after)
        after.update(next_business_due_expansion_count=18, remaining_business_cells=added[1:])
        _save(self.store, after)
        self.assertEqual(amend_business_cells(self.store, hunt, cells + [('Tours', 'fleuriste')]), [{'city': 'Tours', 'activity': 'fleuriste'}])
        self.assertEqual(_load(self.store, hunt)['next_business_due_expansion_count'], 18)
        self.assertEqual(self.store.api_totals()['calls'], 0)
        with self.assertRaises(ValueError):
            amend_business_cells(self.store, hunt, cells, interleave_every=6)

    def test_business_cell_limit_and_validation_reject_entire_invalid_amendment(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        cells = [{'city': 'Ville' + str(i), 'activity': 'fleuriste'} for i in range(20)]
        self.assertEqual(len(amend_business_cells(self.store, hunt, cells)), 20)
        before = _load(self.store, hunt)
        for invalid in ([('Lyon', 'plombier')], [('Paris', 'plombier'), ('site:invalid', 'fleuriste')], [None],
                        [{'city': None, 'activity': 'plombier'}], [{'city': 'Paris', 'activity': 'site:invalide'}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                amend_business_cells(self.store, hunt, invalid)
            self.assertEqual(_load(self.store, hunt), before)

    def test_due_business_cell_follows_unchecked_sites_and_interleaves_five_new_expansions(self):
        hunt = create_hunt(self.store, cities=['Nantes'], error_queries=())
        amend_api_call_limit(self.store, hunt, 1000, reason='Continuation')
        enable_path_expansion(self.store, hunt)
        value = _load(self.store, hunt)
        value['path_expansion_batches_created'] = 13
        _save(self.store, value)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier'), ('Paris', 'fleuriste')])
        value = _load(self.store, hunt)
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'check')
        self.inventory['unchecked_wordpress_site_ids'] = []
        value['current'] = None
        _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'business_search')
        config = self.store.batch(value['current']['id'])['config']
        self.assertEqual(config['queries'], ['plombier Lyon'])
        self.assertEqual(config['max_api_calls'], 1000)
        self.assertEqual((config['max_businesses'], config['max_business_pages'], config['max_gets'], config['max_seconds']), (10, 3, 100, 600))
        self.assertEqual(config['geography_policy'], 'observed_address')
        self.assertEqual(value['next_business_due_expansion_count'], 18)
        value['current'] = None
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kwargs: self.expansion_child(kwargs['owner'])):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'expand')
        self.assertEqual(value['next_business_due_expansion_count'], 18)
        value.update(current=None, path_expansion_batches_created=18)
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=AssertionError('Due business first')):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['cell'], {'city': 'Paris', 'activity': 'fleuriste'})
        self.assertEqual(value['next_business_due_expansion_count'], 23)

    def test_empty_expansion_backlog_does_not_strand_business_cells_before_next_due_count(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier'), ('Paris', 'fleuriste')])
        value = _load(self.store, hunt)
        _begin_next(self.store, value, self.inventory)
        value['current'] = None
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=NoExpansionCandidates):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'business_search')
        self.assertEqual(value['current']['cell']['city'], 'Paris')

    def test_interrupted_business_cell_keeps_child_scope_and_no_agency_growth_source(self):
        hunt = create_hunt(self.store, cities=[], error_queries=())
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier'), ('Paris', 'fleuriste')])
        calls = []
        def run(store, child, **kwargs):
            calls.append(child)
            if len(calls) == 1:
                raise KeyboardInterrupt
            return {'batch': {'id': child, 'state': 'complete'}}
        with patch('wp_public_triage.business.run_business', side_effect=run):
            with self.assertRaises(KeyboardInterrupt):
                self.run_hunt(hunt, client=object(), stop_after_steps=1)
            interrupted = _load(self.store, hunt)
            config = self.store.batch(interrupted['current']['id'])['config']
            result = self.run_hunt(hunt, client=object(), stop_after_steps=1)
        self.assertEqual(calls, [interrupted['current']['id']] * 2)
        self.assertEqual(len(self.store.rows('SELECT id FROM batches')), 1)
        self.assertEqual(result['remaining_business_cells'], [{'city': 'Paris', 'activity': 'fleuriste'}])
        self.assertEqual(result['next_business_due_expansion_count'], 5)
        self.assertEqual(self.store.batch(calls[0])['config'], config)
        self.assertEqual(result['growth_sources'], [])

    def test_completed_business_batch_is_adopted_without_api_or_new_caps(self):
        from wp_public_triage.business import business_configuration
        old = self.store.create_batch(business_configuration('Lyon', 'plombier', max_api_calls=20), source='business')
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (old,))
        hunt = create_hunt(self.store, cities=[], error_queries=())
        amend_api_call_limit(self.store, hunt, 1000, reason='Continuation')
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        with patch('wp_public_triage.business.run_business', side_effect=AssertionError('No repayment')):
            result = self.run_hunt(hunt, stop_after_steps=1)
        self.assertTrue(result['actions'][0]['adopted_existing'])
        self.assertEqual(result['actions'][0]['id'], old)
        self.assertEqual(self.store.api_call_limit(old), 20)
        self.assertEqual(len(self.store.rows('SELECT id FROM batches')), 1)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_business_call_guard_and_explicit_amendment_share_existing_global_ledger(self):
        old = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for number in range(99):
            call, _ = self.store.reserve_api(old, 'fixture', str(number), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        hunt = create_hunt(self.store, cities=[], error_queries=())
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        value = _load(self.store, hunt)
        _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['state'], 'api_call_limit')
        self.assertIsNone(value['current'])
        _save(self.store, value)
        amend_api_call_limit(self.store, hunt, 1000, reason='Continuation')
        value = _load(self.store, hunt)
        _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'business_search')
        self.assertEqual(self.store.api_totals()['calls'], 99)

    def test_business_money_guard_still_allows_existing_free_expansion(self):
        old = self.store.create_batch(configuration())
        self.store.reserve_api(old, 'fixture', 'uncertain', '0.10')
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt, max_batches=1)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        value = _load(self.store, hunt)
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kwargs: self.expansion_child(kwargs['owner'])):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'expand')
        self.assertEqual(len(value['remaining_business_cells']), 1)
        value['current'] = None
        _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['state'], 'budget_limited')
        self.assertEqual(self.store.api_totals()['committed_microusd'], 100000)

    def test_real_business_provider_failure_preserves_unknown_submission_and_free_work(self):
        from wp_public_triage.tests.test_business import BusinessClient
        client = BusinessClient(failure=True)
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt, max_batches=1)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier'), ('Paris', 'fleuriste')])
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kwargs: self.expansion_child(kwargs['owner'])), patch('wp_public_triage.path_expansion.run_path_expansion', return_value={'state': 'complete'}):
            result = self.run_hunt(hunt, client=client, stop_after_steps=2)
        self.assertEqual([action['kind'] for action in result['actions']], ['business_search', 'expand'])
        self.assertEqual(result['api_state'], 'api_unavailable')
        self.assertEqual(client.submissions, 1)
        before = self.store.rows('SELECT * FROM api_calls')
        self.assertEqual(self.run_hunt(hunt, client=client)['state'], 'api_unavailable')
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), before)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM api_calls WHERE state='indeterminate'")['n'], 1)
        self.assertEqual(result['remaining_business_cells'], [{'city': 'Paris', 'activity': 'fleuriste'}])

    def test_adopted_unknown_business_submission_is_never_repaid(self):
        from wp_public_triage.business import business_configuration
        from wp_public_triage.tests.test_business import BusinessClient
        old = self.store.create_batch(business_configuration('Lyon', 'plombier', max_api_calls=100), source='business')
        call, _ = self.store.reserve_api(old, 'search_submit', 'plombier Lyon', '0.0006')
        self.store.finish_api(call['id'], error='fixture uncertain', indeterminate=True)
        hunt = create_hunt(self.store, cities=[], error_queries=())
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        client = BusinessClient()
        result = self.run_hunt(hunt, client=client)
        self.assertEqual(result['state'], 'api_unavailable')
        self.assertEqual(client.submissions, 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM api_calls WHERE operation='search_submit'")['n'], 1)
        self.assertEqual(self.store.api_totals()['committed_microusd'], 600)

    def test_error_priority_uses_only_planned_queries_before_remaining_growth(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=[], error_queries=['undefined_key_wp'])
        prioritize_error_queries(self.store, hunt)
        value = _load(self.store, hunt)
        with patch('wp_public_triage.error_search.create_error_search', return_value='error-child') as create, patch('wp_public_triage.hunt.create_growth', side_effect=AssertionError('Not before planned errors')):
            _begin_next(self.store, value, self.inventory)
        create.assert_called_once_with(self.store, 'undefined_key_wp', max_api_calls=100)
        self.assertEqual(value['current'], {'kind': 'error_search', 'id': 'error-child', 'query_key': 'undefined_key_wp'})
        self.assertEqual(value['growth_sources'][0]['rounds_left'], 3)
        self.assertEqual(value['remaining_error_queries'], [])

    def test_error_priority_follows_unchecked_wordpress_before_due_business_and_expansion(self):
        from wp_public_triage.hunt import add_error_queries
        hunt = create_hunt(self.store, cities=[], error_queries=())
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        add_error_queries(self.store, hunt, ['warning_wp', 'critical_en'])
        prioritize_error_queries(self.store, hunt)
        value = _load(self.store, hunt)
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        with patch('wp_public_triage.hunt._begin_business_cell', side_effect=AssertionError('Errors before business')), \
             patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=AssertionError('Errors before expansion')):
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'check')
            self.inventory['unchecked_wordpress_site_ids'] = []
            value['current'] = None
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'error_search')
        self.assertEqual(value['current']['query_key'], 'warning_wp')
        self.assertEqual(value['remaining_error_queries'], ['critical_en'])
        self.assertEqual(value['remaining_business_cells'], [{'city': 'Lyon', 'activity': 'plombier'}])
        self.assertEqual(value['next_business_due_expansion_count'], 0)
        self.assertEqual(value['path_expansion_batches_created'], 0)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_absent_error_priority_keeps_due_business_then_expansion_order(self):
        hunt = create_hunt(self.store, cities=[], error_queries=['warning_wp'])
        enable_path_expansion(self.store, hunt)
        amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
        value = _load(self.store, hunt)
        with patch('wp_public_triage.error_search.create_error_search', side_effect=AssertionError('Existing order retained')):
            _begin_next(self.store, value, self.inventory)
            self.assertEqual(value['current']['kind'], 'business_search')
            value['current'] = None
            with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kw: self.expansion_child(kw['owner'])):
                _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'expand')
        self.assertEqual(value['remaining_error_queries'], ['warning_wp'])

    def test_blocked_error_priority_preserves_free_expansion_and_query_plan(self):
        for blocker in ('api_unavailable', 'calls', 'money'):
            with self.subTest(blocker=blocker):
                hunt = create_hunt(self.store, cities=[], error_queries=['critical_en'])
                enable_path_expansion(self.store, hunt)
                amend_business_cells(self.store, hunt, [('Lyon', 'plombier')])
                prioritize_error_queries(self.store, hunt)
                value = _load(self.store, hunt)
                if blocker == 'api_unavailable':
                    value['api_state'] = 'api_unavailable'
                totals = {'calls': 97 if blocker == 'calls' else 0,
                          'committed_microusd': 99500 if blocker == 'money' else 0}
                with patch.object(self.store, 'api_totals', return_value=totals), \
                     patch('wp_public_triage.error_search.create_error_search', side_effect=AssertionError('No paid work')), \
                     patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kw: self.expansion_child(kw['owner'])):
                    _begin_next(self.store, value, self.inventory)
                self.assertEqual(value['current']['kind'], 'expand')
                self.assertEqual(value['remaining_error_queries'], ['critical_en'])
                self.assertEqual(value['remaining_business_cells'], [{'city': 'Lyon', 'activity': 'plombier'}])
                self.assertEqual(value['api_state'], 'api_unavailable' if blocker == 'api_unavailable' else None)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_fr_error_priority_uses_three_milli_room_and_preserves_free_work(self):
        for key, committed, expected in (('undefined_key_fr', 98000, 'expand'),
                                          ('undefined_key_fr', 97000, 'error_search'),
                                          ('undefined_key_wp', 98000, 'error_search')):
            with self.subTest(key=key, committed=committed):
                hunt = create_hunt(self.store, cities=[], error_queries=[key])
                enable_path_expansion(self.store, hunt)
                prioritize_error_queries(self.store, hunt)
                value = _load(self.store, hunt)
                with patch.object(self.store, 'api_totals', return_value={'calls': 0, 'committed_microusd': committed}), \
                     patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=lambda store, **kw: self.expansion_child(kw['owner'])):
                    _begin_next(self.store, value, self.inventory)
                self.assertEqual(value['current']['kind'], expected)
                self.assertEqual(value['remaining_error_queries'], [key] if expected == 'expand' else [])
                self.assertIsNone(value['api_state'])
        # Without free work, the same preset is limited before creating a child.
        hunt = create_hunt(self.store, cities=[], error_queries=['undefined_key_fr'])
        value = _load(self.store, hunt)
        with patch.object(self.store, 'api_totals', return_value={'calls': 0, 'committed_microusd': 98000}):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['state'], 'budget_limited')
        self.assertIsNone(value['current'])
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_final_error_batch_is_adopted_without_running_or_repaying_it(self):
        from wp_public_triage.error_search import create_error_search
        batch = create_error_search(self.store, 'warning_wp')
        call, _ = self.store.reserve_api(batch, 'search_submit', 'old submitted query', '0.0006')
        self.store.finish_api(call['id'], error='fixture uncertain', indeterminate=True)
        for state in ('complete', 'limited', 'provider_error'):
            with self.subTest(state=state):
                with self.store.transaction():
                    self.store.db.execute('UPDATE batches SET state=? WHERE id=?', (state, batch))
                hunt = create_hunt(self.store, cities=[], error_queries=['warning_wp'])
                prioritize_error_queries(self.store, hunt)
                before = self.store.batch(batch)
                ledger = self.store.rows('SELECT * FROM api_calls')
                with patch('wp_public_triage.error_search.run_error_search', side_effect=AssertionError('Final child must not run')):
                    result = self.run_hunt(hunt, stop_after_steps=1)
                self.assertEqual(result['actions'][0]['id'], batch)
                self.assertEqual(result['actions'][0]['state'], state)
                self.assertEqual(result['remaining_error_queries'], [])
                self.assertEqual(self.store.batch(batch), before)
                self.assertEqual(self.store.rows('SELECT * FROM api_calls'), ledger)
                self.assertEqual(result['api_state'], 'api_unavailable' if state == 'provider_error' else None)

    def test_prioritized_error_child_resumes_after_submission_without_another_post(self):
        from wp_public_triage.tests.test_business import BusinessClient
        from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
        from wp_public_triage.storage import now
        url = 'https://entreprise.example/'
        client = BusinessClient(items=[{'url': url, 'title': 'Entreprise de fixture'}])
        hunt = create_hunt(self.store, cities=[], error_queries=['warning_wp', 'critical_en'])
        enable_path_expansion(self.store, hunt)
        prioritize_error_queries(self.store, hunt)
        with patch('wp_public_triage.path_expansion.create_path_expansion', side_effect=AssertionError('Errors first')):
            with self.assertRaises(KeyboardInterrupt):
                self.run_hunt(hunt, client=client,
                              collector=lambda *a, **kw: (_ for _ in ()).throw(KeyboardInterrupt()))
            interrupted = _load(self.store, hunt)
            child = interrupted['current']['id']
            self.assertEqual(interrupted['current']['query_key'], 'warning_wp')
            self.assertEqual(interrupted['remaining_error_queries'], ['critical_en'])
            ledger = self.store.rows('SELECT * FROM api_calls')
            before_config = self.store.batch(child)['config']
            page = html_page(url, '<title>Entreprise</title><h1>Entreprise</h1><p>Bienvenue sur notre site public.</p>', fetched_at=now())
            result = self.run_hunt(hunt, client=client, collector=FakeCollector({url: page}), stop_after_steps=1)
        self.assertEqual(result['actions'][0]['id'], child)
        self.assertEqual(result['remaining_error_queries'], ['critical_en'])
        self.assertEqual(result['path_expansion_batches_created'], 0)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), ledger)
        self.assertEqual(self.store.batch(child)['config'], before_config)

    def test_error_priority_still_allows_free_growth_when_api_is_blocked(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, growth_parents=[parent], cities=[])
        prioritize_error_queries(self.store, hunt)
        value = _load(self.store, hunt)
        value['api_state'] = 'api_unavailable'
        with patch('wp_public_triage.hunt.create_growth', return_value='free-child'), patch('wp_public_triage.error_search.create_error_search', side_effect=AssertionError('No paid request')):
            _begin_next(self.store, value, self.inventory)
        self.assertEqual(value['current']['kind'], 'grow')
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_provider_error_is_distinct_from_a_budget_or_empty_plan(self):
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes'])
        def failed(store, child, **kwargs):
            return {'batch': {'id': child, 'state': 'provider_error'}}
        with patch('wp_public_triage.hunt.run_campaign', side_effect=failed):
            result = self.run_hunt(hunt, client=object())
        self.assertEqual(result['state'], 'api_unavailable')
        before = self.store.rows('SELECT * FROM batches')
        self.run_hunt(hunt, client=object())
        self.assertEqual(before, self.store.rows('SELECT * FROM batches'))

    def test_global_call_limit_still_allows_free_checks_then_stops_searches(self):
        old = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for i in range(100):
            call, _ = self.store.reserve_api(old, 'fixture', str(i), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes'])
        result = self.run_hunt(hunt, client=object())
        self.assertEqual(self.runs, ['check-1'])
        self.assertEqual(result['state'], 'api_call_limit')
        self.assertEqual(self.store.api_totals()['calls'], 100)
        self.assertEqual(len(self.store.rows('SELECT * FROM batches')), 1)

    def test_shared_money_reserve_is_not_erased_or_called_an_api_outage(self):
        old = self.store.create_batch(configuration())
        self.store.reserve_api(old, 'fixture', 'uncertain', '0.10')
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes'])
        result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'budget_limited')
        self.assertEqual(result['api_global']['committed_microusd'], 100000)

    def test_low_remaining_call_count_shrinks_search_to_recoverable_city_count(self):
        old = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for i in range(96):
            call, _ = self.store.reserve_api(old, 'fixture', str(i), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes', 'Rennes', 'Tours'])
        result = self.run_hunt(hunt)
        self.assertEqual(result['current']['cities'], ['Nantes'])
        self.assertEqual(result['remaining_cities'], ['Rennes', 'Tours'])
        self.assertEqual(self.store.batch(result['current']['id'])['config']['queries'], ['agence WordPress Nantes'])

    def test_zero_yield_growth_does_not_keep_reallocating_same_source(self):
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, error_queries=(), growth_parents=[parent], cities=[])
        created = []
        def create(store, parent_id, **kwargs):
            child = store.create_batch(configuration(), source='extension')
            created.append(child)
            return child
        def run(store, child, **kwargs):
            return {'batch': {'id': child, 'state': 'complete'}, 'growth': {'newly_observed_client_sites': 0}}
        with patch('wp_public_triage.hunt.create_growth', side_effect=create), patch('wp_public_triage.hunt.run_growth', side_effect=run):
            result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'plan_exhausted')
        self.assertEqual(len(created), 1)
        self.assertEqual(result['growth_sources'][0]['rounds_left'], 0)

    def test_invalid_or_unbounded_plan_is_rejected(self):
        for kwargs in ({'target': 51}, {'target': True}, {'growth_rounds_per_source': 4}, {'max_seconds': 86401},
                       {'cities': ['site:example.org']}, {'pages_per_site': 21}, {'pages_per_site': True}, {'max_check_campaigns': 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                create_hunt(self.store, **kwargs)
        self.assertEqual(self.store.rows("SELECT * FROM metadata WHERE key LIKE 'hunt:%'"), [])

    def test_twenty_page_hunt_and_expansion_preserve_historical_defaults(self):
        ordinary = create_hunt(self.store, error_queries=(), cities=[])
        ordinary_before = _load(self.store, ordinary)
        self.assertEqual(ordinary_before['config']['pages_per_site'], 3)
        deep = create_hunt(self.store, error_queries=(), cities=[], pages_per_site=20)
        self.assertEqual(_load(self.store, deep)['config']['pages_per_site'], 20)
        self.assertTrue(enable_path_expansion(self.store, deep, pages_per_site=20))
        saved = _load(self.store, deep)
        self.assertEqual(saved['config']['path_expansion']['pages_per_site'], 20)
        self.assertFalse(enable_path_expansion(self.store, deep, pages_per_site=20))
        self.assertEqual(_load(self.store, deep), saved)
        self.assertEqual(_load(self.store, ordinary), ordinary_before)

    def test_existing_campaign_is_adopted_instead_of_reposting_city_scope(self):
        from wp_public_triage.campaigns import campaign_configuration
        existing = self.store.create_batch(campaign_configuration(['Nantes', 'Rennes', 'Tours']))
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (existing,))
        hunt = create_hunt(self.store, error_queries=(), cities=['Tours', 'Nantes', 'Rennes'])
        with patch('wp_public_triage.hunt.run_campaign', side_effect=AssertionError('Completed campaign must be read only')):
            result = self.run_hunt(hunt)
        self.assertEqual(result['state'], 'plan_exhausted')
        self.assertEqual(len(self.store.rows('SELECT * FROM batches')), 1)
        self.assertEqual(result['actions'][0]['id'], existing)
        self.assertTrue(result['actions'][0]['adopted_existing'])
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_parent_campaign_cities_are_not_added_again_to_paid_queue(self):
        from wp_public_triage.campaigns import campaign_configuration
        parent = self.store.create_batch(campaign_configuration(['Nantes', 'Rennes', 'Tours']))
        hunt = create_hunt(self.store, error_queries=(), growth_parents=[parent], cities=['Nantes', 'Tours', 'Bordeaux'])
        self.assertEqual(hunt_report(self.store, hunt)['remaining_cities'], ['Bordeaux'])

    def test_api_failure_keeps_partial_sources_for_free_growth_and_checks(self):
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes', 'Rennes', 'Tours'])
        calls = []
        def failed(store, child, **kwargs):
            calls.append(child)
            with store.transaction():
                store.add_discovery(child, 'import', 'synthetic partial source', {'url': 'https://agency.example/', 'title': 'Agence'})
            return {'batch': {'id': child, 'state': 'provider_error'}}
        def create_growth(store, parent, **kwargs):
            return store.create_batch(configuration(), source='extension')
        def run_growth(store, child, **kwargs):
            self.inventory['unchecked_wordpress_site_ids'] = [5]
            return {'batch': {'id': child, 'state': 'complete'}, 'growth': {'newly_observed_client_sites': 0}}
        with patch('wp_public_triage.hunt.run_campaign', side_effect=failed), patch('wp_public_triage.hunt.create_growth', side_effect=create_growth), patch('wp_public_triage.hunt.run_growth', side_effect=run_growth):
            result = self.run_hunt(hunt, client=object())
        self.assertEqual(result['state'], 'api_unavailable')
        self.assertEqual(result['api_state'], 'api_unavailable')
        self.assertEqual([action['kind'] for action in result['actions']], ['search', 'grow', 'check'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.runs, ['check-1'])

    def test_explicit_resume_after_api_limit_can_drain_new_free_checks_without_reopening_api(self):
        old = self.store.create_batch({**configuration(), 'max_api_calls': 100})
        for i in range(100):
            call, _ = self.store.reserve_api(old, 'fixture', str(i), '0')
            self.store.finish_api(call['id'], result={'cost_usd': '0'})
        hunt = create_hunt(self.store, error_queries=(), cities=['Nantes'])
        self.assertEqual(self.run_hunt(hunt)['state'], 'api_call_limit')
        self.inventory['unchecked_wordpress_site_ids'] = [4]
        result = self.run_hunt(hunt, client=object())
        self.assertEqual(result['state'], 'api_call_limit')
        self.assertEqual(self.runs, ['check-1'])
        self.assertEqual(self.store.api_totals()['calls'], 100)

    def test_existing_legacy_growth_pointer_already_advanced_is_not_decremented_twice(self):
        from wp_public_triage.storage import dumps
        parent = self.store.create_batch(configuration(), source='import')
        child = self.store.create_batch(configuration(), source='extension')
        hunt = create_hunt(self.store, error_queries=(), growth_parents=[parent], cities=[])
        key = 'hunt:' + hunt
        manifest = json.loads(self.store.one('SELECT value FROM metadata WHERE key=?', (key,))['value'])
        manifest['state'] = 'interrupted'
        manifest['current'] = {'kind': 'grow', 'id': child, 'source_parent_id': parent}
        manifest['growth_sources'] = [{'parent_batch_id': child, 'rounds_left': 2}]
        with self.store.transaction():
            self.store.db.execute('UPDATE metadata SET value=? WHERE key=?', (dumps(manifest), key))
        report = {'batch': {'id': child, 'state': 'limited'}, 'growth': {'newly_observed_client_sites': 40}}
        with patch('wp_public_triage.hunt.run_growth', return_value=report):
            result = self.run_hunt(hunt, stop_after_steps=1)
        self.assertEqual(result['growth_sources'][0]['rounds_left'], 2)
        self.assertIsNone(result['current'])
        self.assertEqual(result['actions'][0]['id'], child)

    def test_error_query_amendment_is_explicit_idempotent_and_preserves_existing_children(self):
        from wp_public_triage.hunt import add_error_queries
        hunt = create_hunt(self.store, error_queries=(), cities=[])
        self.assertEqual(self.run_hunt(hunt)['state'], 'plan_exhausted')
        self.assertEqual(add_error_queries(self.store, hunt), ['critical_fr', 'database_en', 'fatal_wp'])
        self.assertEqual(add_error_queries(self.store, hunt), [])
        report = hunt_report(self.store, hunt)
        self.assertEqual(len(report['plan_amendments']), 1)
        self.assertEqual(report['state'], 'paused')
        self.assertEqual(report['actions'], [])

    def test_growth_source_amendment_keeps_current_child_rounds_configuration_and_order(self):
        from wp_public_triage.hunt import add_growth_sources
        parent = self.store.create_batch(configuration(), source='import')
        extra = self.store.create_batch(configuration(city='Grenoble'), source='import')
        hunt = create_hunt(self.store, error_queries=(), growth_parents=[parent], cities=['Nantes'])
        self.inventory['unchecked_wordpress_site_ids'] = [1]
        self.backend.run_anomaly_campaign = lambda *args, **kwargs: None
        self.run_hunt(hunt, stop_after_steps=1)
        before = hunt_report(self.store, hunt)
        self.assertEqual(add_growth_sources(self.store, hunt, [extra, extra]), [extra])
        after = hunt_report(self.store, hunt)
        self.assertEqual(after['current'], before['current'])
        self.assertEqual(after['actions'], before['actions'])
        self.assertEqual(after['config'], before['config'])
        self.assertEqual(after['growth_sources'][0], before['growth_sources'][0])
        self.assertEqual(after['remaining_cities'], before['remaining_cities'])
        self.assertEqual(after['growth_sources'][1]['rounds_left'], 3)
        self.assertNotEqual(after['growth_sources'][1]['source_id'], after['growth_sources'][0]['source_id'])
        self.assertEqual(add_growth_sources(self.store, hunt, [extra]), [])
        self.assertEqual(hunt_report(self.store, hunt), after)

    def test_growth_source_amendment_does_not_reset_family_after_its_pointer_advanced(self):
        from wp_public_triage.hunt import add_growth_sources
        from wp_public_triage.storage import dumps
        parent = self.store.create_batch(configuration(), source='import')
        child = self.store.create_batch({**configuration(), 'parent_batch_id': parent}, source='extension')
        hunt = create_hunt(self.store, error_queries=(), growth_parents=[parent], cities=[])
        key = 'hunt:' + hunt
        manifest = json.loads(self.store.one('SELECT value FROM metadata WHERE key=?', (key,))['value'])
        manifest['growth_sources'][0].update(parent_batch_id=child, rounds_left=0)
        with self.store.transaction():
            self.store.db.execute('UPDATE metadata SET value=? WHERE key=?', (dumps(manifest), key))
        before = hunt_report(self.store, hunt)
        self.assertEqual(add_growth_sources(self.store, hunt, [parent, child]), [])
        self.assertEqual(hunt_report(self.store, hunt), before)

    def test_growth_source_amendment_is_atomic_on_invalid_parent_or_thirty_source_limit(self):
        from wp_public_triage.hunt import add_growth_sources
        parents = [self.store.create_batch(configuration(), source='import') for _ in range(30)]
        extra = self.store.create_batch(configuration(), source='import')
        business = self.store.create_batch(configuration(), source='business')
        hunt = create_hunt(self.store, error_queries=(), growth_parents=parents, cities=[])
        before = hunt_report(self.store, hunt)
        for values in ([extra], [extra, business], [extra, 'unknown'], []):
            with self.subTest(values=values), self.assertRaises(ValueError):
                add_growth_sources(self.store, hunt, values)
            self.assertEqual(hunt_report(self.store, hunt), before)

    def test_amended_exhausted_plan_resumes_free_growth_once_without_new_api_budget(self):
        from wp_public_triage.hunt import add_growth_sources
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, error_queries=(), cities=[])
        self.assertEqual(self.run_hunt(hunt)['state'], 'plan_exhausted')
        self.assertEqual(add_growth_sources(self.store, hunt, [parent]), [parent])
        self.assertEqual(hunt_report(self.store, hunt)['state'], 'paused')
        children = []
        def create(store, parent_id, **kwargs):
            child = store.create_batch({**configuration(), 'parent_batch_id': parent_id}, source='extension')
            children.append(child)
            return child
        def run(store, child, **kwargs):
            return {'batch': {'id': child, 'state': 'complete'}, 'growth': {'newly_observed_client_sites': 0}}
        with patch('wp_public_triage.hunt.create_growth', side_effect=create), patch('wp_public_triage.hunt.run_growth', side_effect=run):
            result = self.run_hunt(hunt)
            self.assertEqual(result['state'], 'plan_exhausted')
            self.assertEqual(add_growth_sources(self.store, hunt, [parent]), [])
            self.run_hunt(hunt)
        self.assertEqual(len(children), 1)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_cli_growth_amendment_applies_to_existing_plan_and_rejects_ambiguous_use(self):
        from wp_public_triage.hunt import main
        parent = self.store.create_batch(configuration(), source='import')
        hunt = create_hunt(self.store, error_queries=(), cities=[])
        with patch('wp_public_triage.hunt.run_hunt', return_value={'state': 'paused'}), patch('wp_public_triage.hunt.load_credentials', side_effect=ValueError), patch('sys.stdout', new_callable=io.StringIO):
            code = main(['--db', str(self.store.path), '--resume', hunt, '--add-growth-sources', parent])
            self.assertEqual(code, 2)
            self.assertEqual(main(['--db', str(self.store.path), '--add-growth-sources', parent]), 2)
            self.assertEqual(main(['--db', str(self.store.path), '--resume', hunt, '--report', '--add-growth-sources', parent]), 2)
        self.assertEqual([s['parent_batch_id'] for s in hunt_report(self.store, hunt)['growth_sources']], [parent])

    def test_cli_agency_priority_amends_only_an_existing_non_report_plan(self):
        from wp_public_triage.hunt import main
        hunt = create_hunt(self.store, error_queries=(), cities=['Lille'])
        base = ['--db', str(self.store.path)]
        with patch('wp_public_triage.hunt.run_hunt', return_value={'state': 'paused'}), \
             patch('wp_public_triage.hunt.load_credentials', side_effect=ValueError), \
             patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(main(base + ['--prioritize-agency-sources']), 2)
            self.assertEqual(main(base + ['--resume', hunt, '--report', '--prioritize-agency-sources']), 2)
            self.assertNotIn('prioritize_agency_sources', _load(self.store, hunt)['config'])
            self.assertEqual(main(base + ['--resume', hunt, '--prioritize-agency-sources']), 2)
        self.assertIs(_load(self.store, hunt)['config']['prioritize_agency_sources'], True)

    def test_cli_limit_amendment_requires_existing_plan_and_explicit_reason(self):
        from wp_public_triage.hunt import main
        hunt = create_hunt(self.store, error_queries=(), cities=[])
        base = ['--db', str(self.store.path)]
        with patch('wp_public_triage.hunt.run_hunt', return_value={'state': 'paused'}), patch('wp_public_triage.hunt.load_credentials', side_effect=ValueError), patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(main(base + ['--resume', hunt, '--raise-api-call-limit', '1000']), 2)
            self.assertEqual(hunt_report(self.store, hunt)['config']['max_api_calls'], 100)
            self.assertEqual(main(base + ['--raise-api-call-limit', '1000', '--amendment-reason', 'test']), 2)
            self.assertEqual(main(base + ['--resume', hunt, '--report', '--raise-api-call-limit', '1000', '--amendment-reason', 'test']), 2)
            self.assertEqual(main(base + ['--resume', hunt, '--raise-api-call-limit', '1000', '--amendment-reason', 'Continuation utilisateur']), 2)
        self.assertEqual(hunt_report(self.store, hunt)['config']['max_api_calls'], 1000)
        self.assertEqual(hunt_report(self.store, hunt)['plan_amendments'][0]['reason'], 'Continuation utilisateur')


class HuntIntegrationTests(unittest.TestCase):
    def test_real_business_channel_adds_wordpress_then_normal_path_checks_without_agency_claims(self):
        from wp_public_triage.business import business_report
        from wp_public_triage.storage import now
        from wp_public_triage.tests.test_business import BusinessClient, URL
        from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
        body = '<meta name="generator" content="WordPress 6.8"><title>Atelier Camille</title><h1>Atelier Camille</h1><p>Présentation de notre équipe et des modalités de contact pour demander des informations.</p><a href="/contact/">Contact</a>'
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / 'corpus.sqlite3') as store:
            hunt = create_hunt(store, cities=[], error_queries=(), target=1, pages_per_site=2)
            amend_api_call_limit(store, hunt, 1000, reason='Continuation utilisateur')
            amend_business_cells(store, hunt, [{'city': 'Lyon', 'activity': 'plombier'}])
            collector = FakeCollector({URL: html_page(URL, body, fetched_at=now()),
                                       URL + 'contact/': html_page(URL + 'contact/', '<h1>Page introuvable</h1>', status=404, fetched_at=now())})
            client = BusinessClient()
            with patch('socket.create_connection', side_effect=AssertionError('No network in business hunt integration')):
                result = run_hunt(store, hunt, client=client, collector=collector, progress=lambda _: None)
            self.assertEqual(result['state'], 'target_reached')
            self.assertEqual([action['kind'] for action in result['actions']], ['business_search', 'check'])
            self.assertEqual(result['qualified']['count'], 1)
            self.assertEqual(result['growth_sources'], [])
            self.assertEqual(store.one('SELECT COUNT(*) n FROM relations')['n'], 0)
            self.assertEqual(store.one('SELECT COUNT(*) n FROM claims')['n'], 0)
            self.assertEqual(client.submissions, 1)
            self.assertEqual(store.api_totals()['committed_microusd'], 600)
            business = business_report(store, result['actions'][0]['id'])
            self.assertEqual(business['activity'], 'plombier')
            self.assertEqual(business['targets'][0]['activity_state'], 'unknown')

    def test_real_hunt_expands_only_an_omitted_published_link_and_reaches_target(self):
        from wp_public_triage.paths import create_path_check, run_path_check
        from wp_public_triage.storage import now
        from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
        from wp_public_triage.tests.test_refresh import additional_parent
        url = 'https://client.example/'
        body = '<meta name="generator" content="WordPress 6.8"><h1>Entreprise</h1><p>Entreprise synthétique avec un texte visible suffisamment long et une page contact publiée.</p><a href="/contact/">Contact</a>'
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / 'corpus.sqlite3') as store:
            parent, site_id = additional_parent(store, url)
            initial = create_path_check(store, parent, [site_id], pages_per_site=1)
            with patch('socket.create_connection', side_effect=AssertionError('No network in integration fixture')):
                run_path_check(store, initial, collector=FakeCollector({url: html_page(url, body, fetched_at=now())}), progress=lambda _: None)
                initial_config = store.batch(initial)['config']
                hunt = create_hunt(store, cities=[], error_queries=(), target=1)
                enable_path_expansion(store, hunt, max_batches=1, pages_per_site=5)
                collector = FakeCollector({url + 'contact/': html_page(url + 'contact/', '<h1>Page introuvable</h1>', status=404, fetched_at=now())})
                result = run_hunt(store, hunt, collector=collector, progress=lambda _: None)
            self.assertEqual(result['state'], 'target_reached')
            self.assertEqual(result['qualified']['count'], 1)
            self.assertEqual(collector.calls, [url + 'contact/'])
            self.assertEqual(result['path_expansion_batches_created'], 1)
            self.assertEqual([action['kind'] for action in result['actions']], ['expand'])
            self.assertEqual(store.batch(initial)['config'], initial_config)
            child = store.batch(result['actions'][0]['id'])
            self.assertEqual(child['config']['expansion_owner'], 'hunt:' + hunt)
            self.assertEqual(store.api_totals()['calls'], 0)

    def test_real_anomaly_campaign_and_paths_reach_target_with_published_proof(self):
        from wp_public_triage.refresh import create_refresh, run_refresh
        from wp_public_triage.storage import now
        from wp_public_triage.tests.test_pipeline import FakeCollector, html_page
        from wp_public_triage.tests.test_refresh import additional_parent
        url = 'https://client.example/'
        body = '<meta name="generator" content="WordPress 6.8"><h1>Entreprise</h1><p>Une entreprise de fixture avec du texte public suffisamment long pour une analyse HTML.</p><a href="/contact/">Contact</a>'
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / 'corpus.sqlite3') as store:
            parent, site_id = additional_parent(store, url)
            refresh = create_refresh(store, parent, [site_id])
            pages = {url: html_page(url, body, fetched_at=now()),
                     url + 'contact/': html_page(url + 'contact/', '<h1>Page introuvable</h1>', status=404, fetched_at=now())}
            with patch('socket.create_connection', side_effect=AssertionError('No network in integration fixture')):
                run_refresh(store, refresh, collector=FakeCollector(pages), progress=lambda _: None)
                with store.transaction():
                    store.db.execute("UPDATE technical_analyses SET analyzer_version='older-test-version'")
                hunt = create_hunt(store, cities=[], target=1, pages_per_site=2)
                result = run_hunt(store, hunt, collector=FakeCollector(pages), progress=lambda _: None)
                self.assertEqual(result['state'], 'target_reached')
                self.assertEqual(result['qualified']['count'], 1)
                proof = result['sites'][0]['signals'][0]
                self.assertEqual(proof['url'], url + 'contact/')
                self.assertTrue(proof['link_proofs'])
                self.assertGreater(result['cached_qualification']['analyses_created'], 0)
                self.assertEqual(store.one("SELECT COUNT(*) n FROM technical_analyses WHERE analyzer_version='older-test-version'")['n'], 1)
                before = store.rows('SELECT * FROM observations')
                run_hunt(store, hunt, collector=FakeCollector({}), progress=lambda _: None)
                self.assertEqual(before, store.rows('SELECT * FROM observations'))


if __name__ == '__main__':
    unittest.main()
