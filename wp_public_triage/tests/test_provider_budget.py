"""Explicit provider-enforced budgeting, without rewriting the old ledger."""
import json
from pathlib import Path
import tempfile
import time
import unittest

from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.pipeline import configuration, _api_operation, submit_standard_queries
from wp_public_triage.storage import BudgetExceeded, Store, dumps


def account(limit='0.2'):
    return {'cost_usd': '0', 'balance_usd': '0.9', 'rate_limits': {},
            'cost_limits': {'day': {'total': limit}}}


class StandardClient:
    def __init__(self, refused=False):
        self.posts = 0
        self.refused = refused

    def account(self):
        return account()

    def submit_search(self, query, **kwargs):
        self.posts += 1
        if self.refused:
            raise ProviderError('Limite du compte atteinte.', reported_cost='0')
        return {'cost_usd': '0.0006', 'task_id': '11290000-0000-0000-0000-000000000001'}


class ProviderBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'db.sqlite3'
        self.store = Store(self.path)
        self.config = {**configuration(search_mode='standard'), 'max_api_calls': 1000}
        self.old = self.store.create_batch({**configuration(), 'max_api_calls': 1000}, source='import')
        paid, _ = self.store.reserve_api(self.old, 'historical', 'retained', '0.0998')
        self.store.finish_api(paid['id'], {'cost_usd': '0.0998'})
        call, _ = self.store.reserve_api(self.old, 'account', 'account', '0')
        self.store.finish_api(call['id'], account())
        self.account_id = call['id']

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def authorize(self):
        return self.store.authorize_provider_budget(self.account_id, 'Owner explicitly delegates spending limits to configured provider account.')

    def test_account_reply_alone_never_changes_the_historical_cap(self):
        self.assertEqual(self.store.api_budget_status(), {'cap_usd': '0.10'})
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(self.old, 'search_submit', 'new', '0.0006')
        self.assertEqual(self.store.api_totals()['calls'], 2)

    def test_explicit_policy_allows_whole_batch_and_preserves_history_on_reopen(self):
        before = self.store.rows('SELECT * FROM api_calls ORDER BY id')
        configs = self.store.rows('SELECT id,config_json FROM batches ORDER BY id')
        self.authorize()
        batch = self.store.create_batch(self.config)
        client = StandardClient()
        result = submit_standard_queries(self.store, batch, client, max_submissions=1)
        self.assertEqual((result['submitted'], client.posts), (1, 1))
        self.assertGreater(self.store.api_totals()['committed_microusd'], 100000)
        self.assertEqual(self.store.rows('SELECT * FROM api_calls WHERE id<=? ORDER BY id', (self.account_id,)), before)
        self.assertEqual(self.store.rows('SELECT id,config_json FROM batches WHERE id=?', (self.old,)), configs)
        self.store.close()
        self.store = Store(self.path)
        policy = self.store.api_budget_status()
        self.assertIsNone(policy['cap_usd'])
        self.assertEqual(policy['provider_daily_limit_usd'], '0.2')
        self.assertEqual(self.store.counts(batch)['api_global']['budget_mode'], 'provider_account')

    def test_zero_missing_boolean_or_failed_account_limit_cannot_authorize(self):
        for limit in ['0', None, True, '-1', 'NaN']:
            with self.subTest(limit=limit):
                with self.store.transaction():
                    self.store.db.execute('UPDATE api_calls SET result_json=? WHERE id=?', (dumps(account(limit)), self.account_id))
                with self.assertRaises(ValueError):
                    self.authorize()
                self.assertIsNone(self.store.one("SELECT value FROM metadata WHERE key='api_budget_policy'"))
        with self.store.transaction():
            self.store.db.execute("UPDATE api_calls SET state='failed',result_json=? WHERE id=?", (dumps(account()), self.account_id))
        with self.assertRaises(ValueError):
            self.authorize()

    def test_tampered_account_proof_fails_before_new_reservation(self):
        self.authorize()
        with self.store.transaction():
            self.store.db.execute('UPDATE api_calls SET result_json=? WHERE id=?', (dumps(account('2')), self.account_id))
        count = self.store.api_totals()['calls']
        with self.assertRaises(ValueError):
            self.store.reserve_api(self.old, 'search_submit', 'new', '0.0006')
        self.assertEqual(self.store.api_totals()['calls'], count)

    def test_provider_refusal_is_recorded_and_never_reposted(self):
        self.authorize()
        batch = self.store.create_batch(self.config)
        client = StandardClient(refused=True)
        for _ in range(2):
            with self.assertRaises(ProviderError):
                _api_operation(self.store, batch, client, 'search_submit', 'agence WordPress Lyon', time.monotonic()+5)
        self.assertEqual(client.posts, 1)
        calls = self.store.rows('SELECT state,actual_microusd FROM api_calls WHERE batch_id=?', (batch,))
        self.assertEqual(calls, [{'state': 'failed', 'actual_microusd': 0}])

    def test_call_limit_and_finite_submission_group_are_still_enforced(self):
        self.authorize()
        batch = self.store.create_batch({**self.config, 'max_api_calls': 3})
        with self.assertRaises(BudgetExceeded):
            self.store.check_api_cost(batch, 200001)
        self.store.reserve_api(batch, 'free', 'one', '0')
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(batch, 'free', 'two', '0')
        # Idempotent access to an existing reservation still works at the cap.
        existing, fresh = self.store.reserve_api(batch, 'free', 'one', '0')
        self.assertFalse(fresh)
        self.assertEqual(existing['query'], 'one')


if __name__ == '__main__':
    unittest.main()
