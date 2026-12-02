"""Profile plans keep their exact connector and never borrow unrelated searches."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.corpus_expansion import _child, report, run_plan, submit_plan_searches
from wp_public_triage.management import create_campaign
from wp_public_triage.management_worker import _new_campaign
from wp_public_triage.storage import Store


class ProfileExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'triage.sqlite3')
        self.addCleanup(self.store.close)
        network = patch('socket.create_connection', side_effect=AssertionError('No real network'))
        network.start(); self.addCleanup(network.stop)

    def plan(self, profile='sector', activity='traiteur'):
        job = create_campaign(self.store, {'name': 'Fixture profil', 'channel': 'profile',
                              'profile': profile, 'activity': activity, 'cities': [],
                              'limits': {'max_gets': 30, 'max_seconds': 60, 'max_api_calls': 20}})
        identifier = _new_campaign(self.store, job)
        return identifier, report(self.store, identifier)

    def finish(self, store, batch_id, **options):
        with store.transaction():
            store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch_id,))

    def test_normal_profile_uses_business_collector_and_keeps_both_query_children(self):
        identifier, plan = self.plan()
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=self.finish) as run, \
                patch('wp_public_triage.error_search.run_error_search', side_effect=AssertionError('Wrong engine')):
            result = run_plan(self.store, identifier, client=object(), progress=lambda _: None)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(run.call_count, 2)
        self.assertEqual([call.args[1] for call in run.call_args_list], [step['batch_id'] for step in plan['steps']])
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_php_profile_keeps_specialized_received_page_selection(self):
        identifier, _ = self.plan('public_php_fr', None)
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=AssertionError('Wrong engine')), \
                patch('wp_public_triage.error_search.run_error_search', side_effect=self.finish) as run:
            result = run_plan(self.store, identifier, client=object(), progress=lambda _: None)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_changed_profile_paid_scope_is_rejected_before_any_submission(self):
        identifier, plan = self.plan()
        batch_id = plan['steps'][0]['batch_id']
        config = self.store.batch(batch_id)['config']
        config['queries'] = ['un autre secteur']
        with self.store.transaction():
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?', (json.dumps(config), batch_id))
        with self.assertRaises(ValueError):
            _child(self.store, plan, 0)
        with patch('wp_public_triage.corpus_expansion.submit_standard_queries', side_effect=AssertionError('No provider call')):
            with self.assertRaises(ValueError):
                submit_plan_searches(self.store, identifier, client=object(), progress=lambda _: None)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_wrong_parent_type_cannot_turn_a_profile_into_an_agency_batch(self):
        _, plan = self.plan()
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET source='dataforseo' WHERE id=?", (plan['steps'][0]['batch_id'],))
        with self.assertRaises(ValueError):
            _child(self.store, plan, 0)

    def test_pre_submission_accepts_the_exact_prepared_normal_and_fixed_scopes(self):
        for profile, activity in [('sector', 'traiteur'), ('public_php_fr', None)]:
            identifier, plan = self.plan(profile, activity)
            with patch('wp_public_triage.corpus_expansion.submit_standard_queries', return_value={'submitted': 0, 'reused': 0, 'state': 'ready', 'task_ids': []}) as submit:
                submit_plan_searches(self.store, identifier, client=object(), progress=lambda _: None)
            self.assertEqual(submit.call_count, len(plan['steps']))
            self.assertEqual(self.store.api_totals()['calls'], 0)


if __name__ == '__main__':
    unittest.main()
