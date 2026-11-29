"""Reprise, budgets et preuves de l'élargissement ; aucun accès réel au réseau."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wp_public_triage.campaigns import campaign_configuration
from wp_public_triage.corpus_expansion import create_plan, report, run_plan, submit_plan_searches
from wp_public_triage.pipeline import configuration, discover_agencies
from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.storage import BudgetExceeded, Store


class CorpusExpansionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "corpus.sqlite3")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("Aucun réseau dans les fixtures"))
        network.start()
        self.addCleanup(network.stop)

    def finish(self, store, child, *args, **kwargs):
        store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (child,))
        store.db.commit()

    def parent(self):
        parent = self.store.create_batch(configuration(), source="import")
        self.store.add_discovery(parent, "import", "synthetic", {"url": "https://agency.example/", "title": "Agence"})
        return parent

    def test_invalid_plan_has_no_partial_manifest_or_children(self):
        for steps in ([{"kind": "grow", "from_step": 0}],
                      [{"kind": "search", "cities": ["Paris"]}, {"kind": "search", "cities": ["paris"]}],
                      [{"kind": "search", "cities": ["site:fr"]}],
                      [{"kind": "search", "cities": ["Paris"], "max_cost_usd": "1"}]):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                create_plan(self.store, steps)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'corpus_expansion:%'")["n"], 0)

    def test_create_and_completed_resume_never_allocate_new_children(self):
        steps = [{"kind": "search", "cities": ["Metz", "Nancy"]}]
        plan = create_plan(self.store, steps, max_api_calls=1000)
        self.assertEqual(create_plan(self.store, [{"kind": "search", "cities": ["Nancy", "Metz"]}], max_api_calls=1000), plan)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=self.finish) as run:
            result = run_plan(self.store, plan, client=object(), progress=lambda _: None)
            calls = self.store.api_totals()
            self.assertEqual(result["state"], "complete")
            self.assertEqual(run_plan(self.store, plan, client=object()), result)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(self.store.api_totals(), calls)
            self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 1)

    def test_interrupted_child_and_its_config_and_reservations_are_reused(self):
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}], max_api_calls=1000)
        def interrupt(store, child, client, **kwargs):
            store.reserve_api(child, "search_submit", "fixture", "0.0006")
            raise KeyboardInterrupt
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            run_plan(self.store, plan, client=object(), progress=lambda _: None)
        before = report(self.store, plan)
        child = before["steps"][0]["batch_id"]
        config, calls = self.store.batch(child)["config"], self.store.api_totals()
        self.assertEqual(before["state"], "interrupted")
        def resume(store, existing, client, **kwargs):
            self.assertEqual(existing, child)
            self.assertEqual(store.batch(existing)["config"], config)
            self.assertEqual(store.api_totals(), calls)
            self.finish(store, existing)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=resume):
            run_plan(self.store, plan, client=object(), progress=lambda _: None)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 1)

    def test_adopts_finished_old_campaign_without_changing_its_limits(self):
        old = self.store.create_batch(campaign_configuration(["Paris"], max_api_calls=20))
        self.finish(self.store, old)
        config = self.store.batch(old)["config"]
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}], max_api_calls=1000)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=AssertionError("Ancien lot fini")):
            result = run_plan(self.store, plan, client=object(), progress=lambda _: None)
        self.assertEqual(result["steps"][0]["batch_id"], old)
        self.assertEqual(self.store.batch(old)["config"], config)

    def test_provider_error_child_is_not_resubmitted(self):
        old = self.store.create_batch(campaign_configuration(["Paris"], max_api_calls=1000))
        self.store.db.execute("UPDATE batches SET state='provider_error' WHERE id=?", (old,))
        self.store.db.commit()
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}], max_api_calls=1000)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=AssertionError("Pas de nouveau POST")):
            self.assertEqual(run_plan(self.store, plan, client=object(), progress=lambda _: None)["state"], "stopped")
            run_plan(self.store, plan, client=object(), progress=lambda _: None)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_search_keeps_shared_global_money_cap(self):
        historical = self.store.create_batch(configuration())
        self.store.reserve_api(historical, "fixture", "reserve", "0.1")
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}], max_api_calls=1000)
        def denied(store, child, client, **kwargs):
            with self.assertRaises(BudgetExceeded):
                store.reserve_api(child, "search_submit", "fixture", "0.0006")
            self.finish(store, child)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=denied):
            run_plan(self.store, plan, client=object(), progress=lambda _: None)
        self.assertEqual(self.store.api_totals(), {"calls": 1, "committed_microusd": 100000})

    def test_limited_search_without_results_does_not_invent_growth_or_repeat_post(self):
        steps = [{"kind": "search", "cities": ["Paris"]}, {"kind": "grow", "from_step": 0},
                 {"kind": "grow", "from_step": 1}, {"kind": "search", "cities": ["Nancy"]}]
        plan = create_plan(self.store, steps)
        def limited(store, child, *args, **kwargs):
            store.db.execute("UPDATE batches SET state='limited' WHERE id=?", (child,))
            store.db.commit()
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=limited) as search, \
                patch("wp_public_triage.corpus_expansion.create_growth", side_effect=AssertionError("Pas de référence observée")):
            result = run_plan(self.store, plan, client=object(), progress=lambda _: None)
            run_plan(self.store, plan, client=object(), progress=lambda _: None)
        self.assertEqual(result["state"], "complete")
        self.assertEqual([s["state"] for s in result["steps"]], ["limited", "not_observed", "not_observed", "limited"])
        self.assertEqual(search.call_count, 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 2)

    def test_growth_uses_real_parent_and_frozen_existing_protections(self):
        parent = self.parent()
        plan = create_plan(self.store, [{"kind": "grow", "parent": parent}, {"kind": "grow", "from_step": 0}])
        with patch("wp_public_triage.corpus_expansion.run_growth", side_effect=self.finish):
            result = run_plan(self.store, plan, progress=lambda _: None)
        first, second = [step["batch_id"] for step in result["steps"]]
        for child, origin in ((first, parent), (second, first)):
            config = self.store.batch(child)["config"]
            self.assertEqual(config["parent_batch_id"], origin)
            self.assertEqual(config["entry_policy"], "proven_reference_urls")
            self.assertEqual(config["max_gets"], 300)
            self.assertEqual(config["max_seconds"], 600)
            self.assertEqual(config["max_clients_per_batch"], 40)
            self.assertTrue(self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (child,)))
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_missing_access_does_not_create_paid_child(self):
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}])
        self.assertEqual(run_plan(self.store, plan)["state"], "access_missing")
        self.assertIsNone(report(self.store, plan)["steps"][0]["batch_id"])

    def test_business_step_keeps_sector_and_adopts_finished_scope(self):
        from wp_public_triage.business import business_configuration
        old = self.store.create_batch(business_configuration('Amiens', 'pension canine', max_api_calls=20), source='business')
        self.finish(self.store, old)
        oldconfig = self.store.batch(old)['config']
        steps = [{'kind': 'business', 'city': 'Amiens', 'activity': 'pension canine'}]
        plan = create_plan(self.store, steps, max_api_calls=1000)
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=AssertionError('Ancien lot fini')):
            result = run_plan(self.store, plan, client=object(), progress=lambda _:None)
        self.assertEqual(result['steps'][0]['batch_id'], old)
        self.assertEqual(self.store.batch(old)['config'], oldconfig)

    def test_new_business_uses_shared_pipeline_without_agency_relationship(self):
        steps = [{'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}]
        plan = create_plan(self.store, steps, max_api_calls=1000)
        def collect(store, child, client=None, **kwargs):
            b = store.batch(child)
            self.assertEqual(b['source'], 'business')
            self.assertEqual(b['config']['activity'], 'traiteur')
            self.assertEqual(b['config']['queries'], ['traiteur Albi site officiel'])
            self.assertEqual(b['config']['max_cost_usd'], '0.1')
            self.assertEqual(b['config']['max_api_calls'], 1000)
            self.assertEqual(b['config']['max_gets'], 100)
            self.finish(store, child)
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=collect) as run:
            self.assertEqual(run_plan(self.store, plan, client=object(), progress=lambda _:None)['state'], 'complete')
            run_plan(self.store, plan, client=object())
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.store.rows('SELECT * FROM relations'), [])
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_duplicate_business_or_growing_business_rejected_before_mutation(self):
        business = {'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}
        for steps in ([business, business], [business, {'kind': 'grow', 'from_step': 0}],
                      [{'kind': 'business', 'city': 'Albi', 'activity': 'traiteur', 'query': 'site:fr'}]):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                create_plan(self.store, steps)
        self.assertEqual(self.store.rows('SELECT * FROM batches'), [])

    def test_business_interrupt_retains_child_and_conservative_cost(self):
        plan = create_plan(self.store, [{'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}])
        def interrupt(store, child, **kwargs):
            store.reserve_api(child, 'search_submit', 'fixture', '0.0006')
            raise KeyboardInterrupt
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            run_plan(self.store, plan, client=object(), progress=lambda _:None)
        child = report(self.store, plan)['steps'][0]['batch_id']
        old = self.store.batch(child)['config']
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=self.finish):
            run_plan(self.store, plan, client=object(), progress=lambda _:None)
        self.assertEqual(self.store.batch(child)['config'], old)
        self.assertEqual(self.store.api_totals(), {'calls': 1, 'committed_microusd': 600})

    def test_checkpoint_between_steps_does_not_create_or_reset_next_child(self):
        plan = create_plan(self.store, [{'kind': 'search', 'cities': ['Amiens']},
                                        {'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}])
        with patch('wp_public_triage.corpus_expansion.run_campaign', side_effect=self.finish), \
                patch('wp_public_triage.corpus_expansion.run_business', side_effect=self.finish):
            first = run_plan(self.store, plan, client=object(), progress=lambda _:None, stop_after_steps=1)
            self.assertEqual(first['state'], 'paused')
            child = first['steps'][0]['batch_id']
            config = self.store.batch(child)['config']
            self.assertIsNone(first['steps'][1]['batch_id'])
            second = run_plan(self.store, plan, client=object(), progress=lambda _:None, stop_after_steps=1)
            self.assertEqual(second['state'], 'complete')
            self.assertEqual(second['steps'][0]['batch_id'], child)
            self.assertEqual(self.store.batch(child)['config'], config)
            self.assertEqual(self.store.one('SELECT COUNT(*) n FROM batches')['n'], 2)
        for limit in (0, True, -1):
            with self.assertRaises(ValueError):
                run_plan(self.store, plan, stop_after_steps=limit)

    def test_real_campaign_records_reference_and_cms_without_reposting_on_resume(self):
        from wp_public_triage.campaigns import run_campaign
        from wp_public_triage.tests.test_business import BusinessClient
        from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeCollector, fixtures
        self.store.create_batch({**campaign_configuration(["Paris"]), "poll_seconds": 0})
        plan = create_plan(self.store, [{"kind": "search", "cities": ["Paris"]}])
        client = BusinessClient(items=[{"url": AGENCY_A, "title": "Agence WordPress", "rank": 1}])
        def collect(store, child, api, **kwargs):
            return run_campaign(store, child, api, collector=FakeCollector(fixtures()), **kwargs)
        with patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=collect):
            self.assertEqual(run_plan(self.store, plan, client=client, progress=lambda _: None)["state"], "complete")
        self.assertGreater(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 0)
        self.assertGreater(self.store.one("SELECT COUNT(*) n FROM technical_analyses")["n"], 0)
        calls = self.store.api_totals()
        run_plan(self.store, plan, client=client)
        self.assertEqual(self.store.api_totals(), calls)
        self.assertEqual(client.submissions, 1)

    def test_presubmission_attaches_only_paid_children_and_normal_readers_reuse_them(self):
        import time
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        steps = [{'kind': 'search', 'cities': ['Paris']}, {'kind': 'grow', 'from_step': 0},
                 {'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}]
        plan = create_plan(self.store, steps, max_api_calls=1000)
        client = StandardClient()
        prepared = submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual((prepared['state'], prepared['submitted']), ('ready', 2))
        frozen = report(self.store, plan)
        self.assertEqual(frozen['state'], 'pending')
        self.assertTrue(all(step['state'] == 'pending' for step in frozen['steps']))
        self.assertIsNone(frozen['steps'][1]['batch_id'])
        children = [frozen['steps'][index]['batch_id'] for index in (0, 2)]
        configs = {child: self.store.batch(child)['config'] for child in children}
        self.assertEqual(configs[children[1]]['queries'], ['traiteur Albi site officiel'])
        calls = self.store.api_totals()
        replay = submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual((replay['submitted'], replay['reused']), (0, 2))
        self.assertEqual(self.store.api_totals(), calls)
        self.assertEqual(self.store.rows('SELECT * FROM discoveries'), [])
        def consume(store, child, api=None, *, client=None, **kwargs):
            discover_agencies(store, child, api or client, time.monotonic() + 30, progress=lambda _: None)
            self.finish(store, child)
        with patch('wp_public_triage.corpus_expansion.run_campaign', side_effect=consume), \
                patch('wp_public_triage.corpus_expansion.run_business', side_effect=consume), \
                patch('wp_public_triage.corpus_expansion.run_growth', side_effect=self.finish):
            completed = run_plan(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual(completed['state'], 'complete')
        self.assertEqual((client.accounts, client.submissions, client.reads, client.polls), (2, 2, 2, 2))
        self.assertEqual(self.store.api_totals()['committed_microusd'], 1200)
        for child in children:
            self.assertEqual(self.store.batch(child)['config'], configs[child])

    def test_presubmission_boundary_refuses_partial_child_then_submits_that_whole_child(self):
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        plan = create_plan(self.store, [{'kind': 'search', 'cities': ['Paris', 'Nancy']}], max_api_calls=1000)
        client = StandardClient()
        first = submit_plan_searches(self.store, plan, client=client, max_submissions=1, progress=lambda _: None)
        child = report(self.store, plan)['steps'][0]['batch_id']
        self.assertEqual((first['state'], first['submitted']), ('paused', 0))
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), [])
        config = self.store.batch(child)['config']
        second = submit_plan_searches(self.store, plan, client=client, max_submissions=2, progress=lambda _: None)
        self.assertEqual((second['state'], second['submitted'], second['reused']), ('ready', 2, 0))
        self.assertEqual((client.accounts, client.submissions, client.reads, client.polls), (1, 2, 0, 0))
        self.assertEqual(report(self.store, plan)['steps'][0]['batch_id'], child)
        self.assertEqual(self.store.batch(child)['config'], config)
        self.assertEqual(self.store.one('SELECT COUNT(*) n FROM batches')['n'], 1)

    def test_presubmission_validates_all_paid_children_before_any_account(self):
        from wp_public_triage.business import business_configuration
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        old = self.store.create_batch({**business_configuration('Albi', 'traiteur'),
                                       'queries': ['site:fixture.example']}, source='business')
        plan = create_plan(self.store, [{'kind': 'search', 'cities': ['Paris']},
                                       {'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}])
        client = StandardClient()
        with self.assertRaisesRegex(ValueError, 'Validation locale'):
            submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual((client.accounts, client.submissions), (0, 0))
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'), [])
        # An invalid existing Standard query is rejected before adoption, rather
        # than silently replaced by a new paid search with a different query.
        self.assertIsNone(report(self.store, plan)['steps'][1]['batch_id'])
        self.assertEqual(self.store.one("SELECT count(*) n FROM batches WHERE source='business'")['n'], 1)

    def test_presubmission_conserves_finished_legacy_quotas_and_missing_access(self):
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        old = self.store.create_batch(campaign_configuration(['Paris'], max_api_calls=20))
        self.finish(self.store, old)
        config = self.store.batch(old)['config']
        plan = create_plan(self.store, [{'kind': 'search', 'cities': ['Paris']},
                                       {'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'}], max_api_calls=1000)
        missing = submit_plan_searches(self.store, plan)
        self.assertEqual(missing['state'], 'access_missing')
        self.assertTrue(all(step['batch_id'] is None for step in report(self.store, plan)['steps']))
        client = StandardClient()
        prepared = submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual(prepared['submitted'], 1)
        self.assertEqual(self.store.batch(old)['config'], config)
        self.assertEqual(report(self.store, plan)['steps'][0]['batch_id'], old)
        self.assertEqual((client.accounts, client.submissions), (1, 1))

    def test_presubmission_uncertain_post_stops_later_children_and_preserves_charge(self):
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        plan = create_plan(self.store, [{'kind': 'business', 'city': 'Albi', 'activity': 'traiteur'},
                                       {'kind': 'search', 'cities': ['Paris']}], max_api_calls=1000)
        client = StandardClient()
        def uncertain(*args, **kwargs):
            client.submissions += 1
            raise ProviderError('Résultat inconnu de fixture', indeterminate=True)
        client.submit_search = uncertain
        first = submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual((first['state'], first['submissions_created'], first['submitted']), ('stopped', 1, 0))
        self.assertTrue(first['indeterminate'])
        children = [step['batch_id'] for step in report(self.store, plan)['steps']]
        self.assertTrue(all(children))
        second = submit_plan_searches(self.store, plan, client=client, progress=lambda _: None)
        self.assertEqual((second['state'], second['submissions_created']), ('stopped', 0))
        self.assertEqual((client.accounts, client.submissions, client.reads, client.polls), (1, 1, 0, 0))
        self.assertEqual(self.store.api_totals(), {'calls': 2, 'committed_microusd': 600})

    def test_presubmission_pauses_before_seventh_account_without_reservation_or_sleep(self):
        from datetime import datetime,timedelta,timezone
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        steps=[{'kind':'business','city':'Zone '+str(n),'activity':'traiteur'} for n in range(7)]
        plan=create_plan(self.store,steps,max_api_calls=1000)
        client=StandardClient()
        clock=datetime.now(timezone.utc)
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock), \
                patch('wp_public_triage.storage.now',return_value=clock.isoformat()), \
                patch('wp_public_triage.pipeline.time.sleep',side_effect=AssertionError('No wait')):
            first=submit_plan_searches(self.store,plan,client=client,progress=lambda _:None)
            before=self.store.rows('SELECT * FROM api_calls')
            second=submit_plan_searches(self.store,plan,client=client,progress=lambda _:None)
        self.assertEqual((first['state'],first['submitted']),('paused',6))
        self.assertGreater(first['retry_after_seconds'],0)
        self.assertEqual((second['state'],second['submitted']),('paused',0))
        self.assertEqual(self.store.rows('SELECT * FROM api_calls'),before)
        self.assertEqual((client.accounts,client.submissions,client.reads,client.polls),(6,6,0,0))
        self.assertTrue(all(step['state']=='pending' for step in report(self.store,plan)['steps']))
        later=clock+timedelta(seconds=61)
        with patch('wp_public_triage.pipeline._account_clock',return_value=later), \
                patch('wp_public_triage.storage.now',return_value=later.isoformat()):
            third=submit_plan_searches(self.store,plan,client=client,progress=lambda _:None)
        self.assertEqual((third['state'],third['submitted'],third['reused']),('ready',1,6))
        self.assertEqual((client.accounts,client.submissions),(7,7))

    def test_explicit_account_amendment_resumes_same_provider_error_child_without_erasing_refusal(self):
        import time
        from datetime import datetime,timedelta,timezone
        from wp_public_triage.pipeline import authorize_account_rate_retry
        from wp_public_triage.tests.test_standard_pipeline import StandardClient
        old=self.store.create_batch(campaign_configuration(['Paris'],max_api_calls=1000))
        call,_=self.store.reserve_api(old,'account','account','0')
        self.store.finish_api(call['id'],error='Tâche DataForSEO non aboutie (code API 40202).',reported_cost='0')
        clock=datetime.now(timezone.utc)
        self.store.db.execute('UPDATE api_calls SET created_at=? WHERE id=?',((clock-timedelta(seconds=61)).isoformat(),call['id']))
        self.store.db.execute("UPDATE batches SET state='provider_error' WHERE id=?",(old,))
        self.store.db.commit()
        original=self.store.one('SELECT * FROM api_calls WHERE id=?',(call['id'],))
        config=self.store.batch(old)['config']
        plan=create_plan(self.store,[{'kind':'search','cities':['Paris']}],max_api_calls=1000)
        client=StandardClient()
        with patch('wp_public_triage.pipeline._account_clock',return_value=clock):
            authorize_account_rate_retry(self.store,call['id'],'Reprise ciblée après cadence fournisseur')
            prepared=submit_plan_searches(self.store,plan,client=client,progress=lambda _:None)
            def consume(store,child,api,**kwargs):
                discover_agencies(store,child,api,time.monotonic()+30,progress=lambda _:None)
                self.finish(store,child)
            with patch('wp_public_triage.corpus_expansion.run_campaign',side_effect=consume):
                finished=run_plan(self.store,plan,client=client,progress=lambda _:None)
        self.assertEqual((prepared['state'],prepared['submitted']),('ready',1))
        self.assertEqual(finished['state'],'complete')
        self.assertEqual(finished['steps'][0]['batch_id'],old)
        self.assertEqual(self.store.batch(old)['config'],config)
        self.assertEqual(self.store.one('SELECT * FROM api_calls WHERE id=?',(call['id'],)),original)
        self.assertEqual((client.accounts,client.submissions,client.reads,client.polls),(1,1,1,1))


if __name__ == "__main__":
    unittest.main()
