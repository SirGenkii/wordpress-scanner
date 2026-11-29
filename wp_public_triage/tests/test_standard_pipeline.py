"""Source asynchrone : coût à la soumission, reprise et relais non attribués."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.pipeline import (AccountRateDeferred, _api_operation, authorize_account_rate_retry,
                                      configuration, run_batch, seed_agencies, submit_standard_queries)
from wp_public_triage.storage import BudgetExceeded, Store
from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.discovery import discovery_selection
from wp_public_triage.tests.test_pipeline import FakeCollector, fixtures, AGENCY_A


TASK = "12345678-abcd-1234-abcd-123456789abc"


class StandardClient:
    timeout = 30

    def __init__(self):
        self.submissions = 0
        self.reads = 0
        self.polls = 0
        self.accounts = 0

    def account(self):
        self.accounts += 1
        return {"cost_usd": "0", "balance_usd": "1"}

    def submit_search(self, query, city):
        self.submissions += 1
        return {"cost_usd": "0.0006", "task_id": TASK, "request_id": TASK, "state": "submitted"}

    def pending_tasks_ready(self):
        self.polls += 1
        return {"cost_usd": "0", "task_ids": [TASK]}

    def get_search(self, task_id):
        self.reads += 1
        return {"cost_usd": "0", "task_cost_usd": "0.0006", "task_id": TASK,
                "state": "done", "items": [{"url": AGENCY_A, "title": "Agence WordPress", "type": "organic"}]}


class StandardPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "corpus.sqlite3")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_paid_operator_configuration_is_rejected_before_any_call_or_reservation(self):
        batch = self.store.create_batch({**configuration(search_mode='standard'), 'queries': ['site:fixture.example WordPress']})
        client = StandardClient()
        with patch.object(client, 'account', side_effect=AssertionError('No account request')) as account:
            with self.assertRaisesRegex(ValueError, 'Validation locale'):
                run_batch(self.store, batch, client, FakeCollector({}), progress=lambda _: None)
        account.assert_not_called()
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), [])
        self.assertEqual(self.store.batch(batch)['state'], 'interrupted')

    def test_submission_and_free_retrieval_resume_without_double_charge(self):
        batch = self.store.create_batch(configuration(search_mode="standard"))
        client = StandardClient()
        collector = FakeCollector(fixtures())
        run_batch(self.store, batch, client, collector, progress=lambda _: None, stop_after=1)
        run_batch(self.store, batch, client, collector, progress=lambda _: None)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(client.reads, 1)
        self.assertEqual(client.polls, 1)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)
        self.assertEqual(self.store.api_totals()["calls"], 4)
        self.assertGreater(self.store.summary(batch)["relations"], 0)

    def test_unresolved_engine_redirects_and_directories_remain_discoveries(self):
        batch = self.store.create_batch(configuration(search_mode="standard"))
        items = [{"url": "https://google.com/goto?url=opaque", "title": "Agence réelle à résoudre"},
                 {"url": "https://google.fr/url?q=opaque", "title": "Autre agence à résoudre"},
                 {"url": "https://listing.example/", "title": "Comparatif des agences WordPress Lyon"},
                 {"url": AGENCY_A, "title": "Agence WordPress"}]
        for item in items:
            self.store.add_discovery(batch, "dataforseo", "fixture", item)
        seed_agencies(self.store, batch)
        self.assertEqual(len(self.store.rows("SELECT * FROM discoveries")), 4)
        tasks = self.store.rows("SELECT * FROM tasks")
        self.assertEqual([t["url"] for t in tasks], [AGENCY_A])
        self.assertEqual(len(self.store.rows("SELECT * FROM organizations")), 1)

    def test_real_list_title_is_a_directory_candidate_not_a_verified_agency(self):
        result = discovery_selection({"url": "https://listing.example/", "title": "Les meilleurs agences WordPress à Lyon en 2024"})
        self.assertEqual(result, "directory_candidate")

    def test_readiness_race_is_pending_without_resubmitting_the_paid_task(self):
        config = configuration(search_mode="standard")
        config["poll_seconds"] = 0
        batch = self.store.create_batch(config)
        client = StandardClient()
        real_get = client.get_search
        seen = []
        def eventually_ready(task_id):
            seen.append(task_id)
            if len(seen) == 1:
                return {"state": "pending", "cost_usd": "0", "task_id": task_id, "items": []}
            return real_get(task_id)
        client.get_search = eventually_ready
        run_batch(self.store, batch, client, FakeCollector(fixtures()), progress=lambda _: None)
        self.assertEqual(client.submissions, 1)
        self.assertEqual(seen, [TASK, TASK])
        self.assertEqual(self.store.api_totals()["committed_microusd"], 600)
        self.assertGreater(self.store.summary(batch)["relations"], 0)

    def test_presubmission_never_waits_or_reads_and_normal_run_reuses_task_and_account(self):
        config = configuration(search_mode="standard")
        batch = self.store.create_batch(config)
        self.store.db.execute("UPDATE batches SET elapsed_seconds=3 WHERE id=?", (batch,))
        self.store.db.commit()
        client = StandardClient()
        with patch("wp_public_triage.pipeline.time.sleep", side_effect=AssertionError("No wait")), \
                patch.object(client, "pending_tasks_ready", side_effect=AssertionError("No readiness read")), \
                patch.object(client, "get_search", side_effect=AssertionError("No result read")):
            result = submit_standard_queries(self.store, batch, client)
            replay = submit_standard_queries(self.store, batch, client)
        self.assertEqual((result["submitted"], replay["submitted"], replay["reused"]), (1, 0, 1))
        self.assertEqual(result["task_ids"], [TASK])
        self.assertEqual(self.store.rows("SELECT * FROM discoveries"), [])
        self.assertEqual(self.store.rows("SELECT * FROM tasks"), [])
        self.assertEqual(self.store.batch(batch)["config"], config)
        self.assertEqual(self.store.batch(batch)["state"], "pending")
        self.assertIsNone(self.store.batch(batch)["active_started_at"])
        self.assertGreaterEqual(self.store.batch(batch)["elapsed_seconds"], 3)
        run_batch(self.store, batch, client, FakeCollector(fixtures()), progress=lambda _: None, stop_after=1)
        self.assertEqual((client.accounts, client.submissions, client.reads, client.polls), (1, 1, 1, 1))
        calls = self.store.api_totals()
        submit_standard_queries(self.store, batch, client)
        run_batch(self.store, batch, client, FakeCollector(fixtures()), progress=lambda _: None)
        self.assertEqual(self.store.api_totals(), calls)

    def test_presubmission_keeps_uncertain_charge_and_never_repeats_account_or_post(self):
        batch = self.store.create_batch(configuration(search_mode="standard"))
        client = StandardClient()
        def uncertain(*args, **kwargs):
            client.submissions += 1
            raise ProviderError("Réponse inconnue de fixture", indeterminate=True)
        client.submit_search = uncertain
        for _ in range(2):
            with self.assertRaises(ProviderError):
                submit_standard_queries(self.store, batch, client)
        self.assertEqual((client.accounts, client.submissions), (1, 1))
        self.assertEqual(self.store.api_totals(), {"calls": 2, "committed_microusd": 600})
        self.assertEqual(self.store.one("SELECT state FROM api_calls WHERE operation='search_submit'")["state"], "indeterminate")
        self.assertIsNone(self.store.batch(batch)["active_started_at"])

    def test_presubmission_stops_before_account_at_global_money_cap_and_historical_call_cap(self):
        historical = self.store.create_batch({**configuration(), "max_api_calls": 1000})
        self.store.reserve_api(historical, "fixture", "old-reserve", "0.0994")
        batch = self.store.create_batch(configuration(search_mode="standard"))
        client = StandardClient()
        submit_standard_queries(self.store, batch, client)
        self.assertEqual(self.store.api_totals()["committed_microusd"], 100000)
        next_batch = self.store.create_batch(configuration(city="Grenoble", search_mode="standard"))
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, next_batch, client)
        self.assertEqual((client.accounts, client.submissions), (1, 1))
        self.assertEqual(self.store.batch(next_batch)["config"]["max_cost_usd"], "0.1")
        legacy = self.store.create_batch({**configuration(city="Annecy", search_mode="standard"), "max_api_calls": 2})
        old_config = self.store.batch(legacy)["config"]
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, legacy, client)
        self.assertEqual(self.store.batch(legacy)["config"], old_config)
        self.assertEqual((client.accounts, client.submissions), (1, 1))

    def test_presubmission_leaves_call_slots_for_previously_paid_tasks(self):
        config = {**configuration(search_mode="standard"), "max_api_calls": 5}
        batch = self.store.create_batch(config)
        client = StandardClient()
        submit_standard_queries(self.store, batch, client)
        other = self.store.create_batch({**config, "city": "Grenoble", "queries": ["agence WordPress Grenoble"]})
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, other, client)
        self.assertEqual((client.accounts, client.submissions), (1, 1))
        run_batch(self.store, batch, client, FakeCollector(fixtures()), progress=lambda _: None)
        self.assertEqual(self.store.api_totals()["calls"], 4)

    def test_presubmission_validates_payload_mode_account_balance_and_existing_duration(self):
        client = StandardClient()
        invalid = self.store.create_batch({**configuration(search_mode="standard"), "queries": ["site:fixture.example"]})
        with self.assertRaisesRegex(ValueError, "Validation locale"):
            submit_standard_queries(self.store, invalid, client)
        live = self.store.create_batch(configuration())
        with self.assertRaises(ValueError):
            submit_standard_queries(self.store, live, client)
        expired = self.store.create_batch(configuration(search_mode="standard"))
        self.store.db.execute("UPDATE batches SET elapsed_seconds=600 WHERE id=?", (expired,))
        self.store.db.commit()
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, expired, client)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls"), [])
        batch = self.store.create_batch(configuration(search_mode="standard"))
        with patch.object(client, "account", return_value={"cost_usd": "0", "balance_usd": "0.0005"}):
            with self.assertRaises(ProviderError):
                submit_standard_queries(self.store, batch, client)
        self.assertEqual(self.store.api_totals(), {"calls": 1, "committed_microusd": 0})
        self.assertEqual(client.submissions, 0)

    def test_presubmission_preserves_query_city_mapping_and_refuses_a_partial_batch(self):
        config = {**configuration(city="Paris / Nancy", search_mode="standard"),
                  "queries": ["agence WordPress Paris", "agence WordPress Nancy"],
                  "search_city_by_query": {"agence WordPress Paris": "Paris", "agence WordPress Nancy": "Nancy"}}
        batch = self.store.create_batch(config)
        client = StandardClient()
        calls = []
        def submit(query, city):
            calls.append((query, city))
            return {"cost_usd": "0.0006", "task_id": TASK + str(len(calls)), "state": "submitted"}
        client.submit_search = submit
        first = submit_standard_queries(self.store, batch, client, max_submissions=1)
        self.assertEqual((first["state"], first["pending_submissions"]), ("paused", 2))
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), [])
        second = submit_standard_queries(self.store, batch, client, max_submissions=2)
        self.assertEqual((second["submitted"], second["reused"], second["pending_submissions"]), (2, 0, 0))
        self.assertEqual(calls, [(query, config["search_city_by_query"][query]) for query in config["queries"]])
        self.assertEqual(client.accounts, 1)
        self.assertEqual(self.store.batch(batch)["config"], config)

    def account_fixture(self, clock, *, state='done', code='40202', cost='0', seconds_ago=0, limit=6, batch=None):
        batch = batch or self.store.create_batch(configuration(search_mode='standard'))
        call, _ = self.store.reserve_api(batch, 'account', 'account', '0')
        if state == 'done':
            self.store.finish_api(call['id'], result={'cost_usd': cost, 'balance_usd': '1',
                'rate_limits': {'minute': {'appendix': {'user_data': str(limit)}}}})
        else:
            self.store.finish_api(call['id'], error='Tâche DataForSEO non aboutie (code API '+code+').',
                                  indeterminate=state == 'indeterminate', reported_cost=cost)
        self.store.db.execute('UPDATE api_calls SET created_at=? WHERE id=?', ((clock-timedelta(seconds=seconds_ago)).isoformat(),call['id']))
        self.store.db.commit()
        return batch, call['id']

    def test_whole_batch_guard_covers_cash_and_all_calls_before_any_new_payment(self):
        config = {**configuration(search_mode='standard'), 'queries': ['agence WordPress Paris','agence WordPress Nancy']}
        historical = self.store.create_batch(configuration())
        self.store.reserve_api(historical, 'fixture', 'historical-reserve', '0.0994')
        batch = self.store.create_batch(config)
        client = StandardClient()
        result = submit_standard_queries(self.store, batch, client, max_submissions=1)
        self.assertEqual((result['state'],result['submitted']),('paused',0))
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, batch, client)
        self.assertEqual((client.accounts,client.submissions), (0,0))
        self.assertEqual(self.store.api_totals(), {'calls':1,'committed_microusd':99400})
        self.store.finish_api(self.store.one('SELECT id FROM api_calls')['id'], result={'cost_usd':'0'})
        tight = self.store.create_batch({**config,'max_api_calls':5})
        with self.assertRaises(BudgetExceeded):
            submit_standard_queries(self.store, tight, client)
        self.assertEqual((client.accounts,client.submissions), (0,0))

    def test_old_partial_batch_is_completed_before_a_new_batch_can_be_paid(self):
        config = {**configuration(search_mode='standard'),'max_api_calls':6,
                  'queries':['agence WordPress Paris','agence WordPress Nancy']}
        batch = self.store.create_batch(config)
        client = StandardClient()
        task_ids=[]
        original_submit=client.submit_search
        def distinct_submit(query,city):
            submitted=original_submit(query,city)
            task_ids.append(TASK+str(client.submissions))
            return {**submitted,'task_id':task_ids[-1]}
        def ready():
            client.polls+=1
            return {'cost_usd':'0','task_ids':task_ids}
        client.submit_search=distinct_submit
        client.pending_tasks_ready=ready
        import time
        _api_operation(self.store,batch,client,'account','account',time.monotonic()+30)
        _api_operation(self.store,batch,client,'search_submit',config['queries'][0],time.monotonic()+30)
        other = self.store.create_batch({**configuration(city='Tours',search_mode='standard'),'max_api_calls':1000})
        with self.assertRaisesRegex(BudgetExceeded,'partiellement'):
            submit_standard_queries(self.store,other,client)
        self.assertEqual((client.accounts,client.submissions),(1,1))
        submit_standard_queries(self.store,batch,client)
        run_batch(self.store,batch,client,FakeCollector(fixtures()),progress=lambda _:None)
        self.assertEqual(client.submissions,2)
        self.assertEqual((client.reads,client.polls),(2,1))
        self.assertEqual(self.store.api_totals()['committed_microusd'],1200)

    def test_account_rate_window_counts_failed_attempts_and_returns_paused_in_all_readers(self):
        from wp_public_triage.business import business_configuration,run_business
        from wp_public_triage.error_search import create_error_search,run_error_search
        clock=datetime(2026,11,26,18,tzinfo=timezone.utc)
        for n in range(6):
            self.account_fixture(clock,state='failed' if n == 5 else 'done')
        client=StandardClient()
        before=self.store.rows('SELECT * FROM api_calls')
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            batch=self.store.create_batch(configuration(search_mode='standard'))
            with self.assertRaises(AccountRateDeferred):
                submit_standard_queries(self.store,batch,client)
            self.assertEqual(run_batch(self.store,batch,client,FakeCollector({}),progress=lambda _:None)['batch']['state'],'paused')
            business=self.store.create_batch(business_configuration('Albi','traiteur'),source='business')
            self.assertEqual(run_business(self.store,business,client=client,collector=FakeCollector({}),progress=lambda _:None)['batch']['state'],'paused')
            errors=create_error_search(self.store,'undefined_key_wp')
            self.assertEqual(run_error_search(self.store,errors,client=client,collector=FakeCollector({}),progress=lambda _:None)['state'],'paused')
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'),before)
        self.assertEqual((client.accounts,client.submissions,client.reads,client.polls),(0,0,0,0))
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock+timedelta(seconds=61)):
            submit_standard_queries(self.store,batch,client)
        self.assertEqual((client.accounts,client.submissions),(1,1))

    def test_retained_lower_account_cadence_and_cached_account_are_respected(self):
        clock=datetime(2026,11,26,18,tzinfo=timezone.utc)
        self.account_fixture(clock,limit=2)
        cached,_=self.account_fixture(clock,limit=2)
        client=StandardClient()
        new=self.store.create_batch(configuration(search_mode='standard'))
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            with self.assertRaises(AccountRateDeferred):
                submit_standard_queries(self.store,new,client)
            submit_standard_queries(self.store,cached,client)
        self.assertEqual((client.accounts,client.submissions),(0,1))

    def test_authorized_account_rate_retry_is_metadata_only_idempotent_and_reused_by_reader(self):
        clock=datetime(2026,11,26,18,tzinfo=timezone.utc)
        batch,call_id=self.account_fixture(clock,state='failed',seconds_ago=61)
        original=self.store.one('SELECT * FROM api_calls WHERE id=?',(call_id,))
        client=StandardClient()
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            authorization=authorize_account_rate_retry(self.store,call_id,'Reprise ciblée du compte après la fenêtre fournisseur')
            self.assertEqual(authorize_account_rate_retry(self.store,call_id,'Même demande répétée'),authorization)
            self.assertEqual(self.store.api_totals(),{'calls':1,'committed_microusd':0})
            self.assertEqual(client.accounts,0)
            self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?',(call_id,)),original)
            submit_standard_queries(self.store,batch,client)
            run_batch(self.store,batch,client,FakeCollector(fixtures()),progress=lambda _:None)
        self.assertEqual((client.accounts,client.submissions,client.reads,client.polls),(1,1,1,1))
        retry=self.store.one("SELECT * FROM api_calls WHERE query=?",(authorization['retry_query'],))
        self.assertEqual((retry['batch_id'],retry['operation'],retry['actual_microusd']),(batch,'account',0))
        self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?',(call_id,)),original)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'account_rate_retry:%'")['n'],1)
        with self.assertRaises(ValueError):
            authorize_account_rate_retry(self.store,retry['id'],'Une autre relance serait interdite')

    def test_account_retry_refuses_early_unknown_cost_uncertain_wrong_operation_and_other_refusals(self):
        clock=datetime(2026,11,26,18,tzinfo=timezone.utc)
        invalid=[]
        for kwargs in ({'seconds_ago':59},{'code':'40203','seconds_ago':61},{'state':'indeterminate','seconds_ago':61},
                       {'cost':None,'seconds_ago':61},{'cost':'0.0006','seconds_ago':61},{'state':'done','seconds_ago':61}):
            _,cid=self.account_fixture(clock,state=kwargs.pop('state','failed'),**kwargs);invalid.append(cid)
        batch=self.store.create_batch(configuration(search_mode='standard'))
        cid,_=self.store.reserve_api(batch,'search_submit','fixture','0.0006')
        self.store.finish_api(cid['id'],error='Tâche DataForSEO non aboutie (code API 40202).',reported_cost='0')
        invalid.append(cid['id'])
        before=self.store.rows('SELECT * FROM api_calls')
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            for cid in invalid:
                with self.subTest(call=cid),self.assertRaises(ValueError):
                    authorize_account_rate_retry(self.store,cid,'Une reprise non admissible')
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'),before)
        self.assertEqual(self.store.rows("SELECT * FROM metadata WHERE key LIKE 'account_rate_retry:%'"),[])

    def test_authorized_account_get_is_attempted_only_once_even_if_that_get_is_uncertain(self):
        clock=datetime(2026,11,26,18,tzinfo=timezone.utc)
        batch,cid=self.account_fixture(clock,state='failed',seconds_ago=61)
        client=StandardClient()
        attempts=[]
        def uncertain():
            attempts.append(1)
            raise ProviderError('GET interrompu de fixture',indeterminate=True)
        client.account=uncertain
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            authorize_account_rate_retry(self.store,cid,'Une seule relance du compte autorisée')
            for _ in range(2):
                with self.assertRaises(ProviderError):
                    submit_standard_queries(self.store,batch,client)
                authorize_account_rate_retry(self.store,cid,'Répétition idempotente')
        self.assertEqual((len(attempts),client.submissions),(1,0))
        self.assertEqual(self.store.api_totals(),{'calls':2,'committed_microusd':0})

    def test_presubmission_global_deadline_does_not_restart_for_each_api_call(self):
        batch=self.store.create_batch(configuration(search_mode='standard'))
        client=StandardClient()
        with patch('wp_public_triage.pipeline.time.monotonic',side_effect=[100,100.2,101.1,101.2]):
            with self.assertRaises(BudgetExceeded):
                submit_standard_queries(self.store,batch,client,seconds=1)
        self.assertEqual((client.accounts,client.submissions),(1,0))
        self.assertEqual(self.store.api_totals(),{'calls':1,'committed_microusd':0})
        self.assertGreaterEqual(self.store.batch(batch)['elapsed_seconds'],1)
        self.assertIsNone(self.store.batch(batch)['active_started_at'])


if __name__ == "__main__":
    unittest.main()
