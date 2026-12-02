"""The resume button, remaining-page budget and cooperative API lane work together."""
import json
import time
import unittest
from unittest.mock import patch

from wp_public_triage.anomaly_campaign import VERSION as PATH_VERSION, _load, _save as save_paths
from wp_public_triage.collection_schedule import collection_schedule
from wp_public_triage.management import _public, _save, create_campaign, get_job, job_action
from wp_public_triage.management_worker import _dispatch, _new_campaign, _prepare_path_continuations
from wp_public_triage.paths import run_path_check
from wp_public_triage.provider_lane import tick_provider_lane
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.storage import Store, now
from wp_public_triage.tests import test_path_continuation as path_fixture
from wp_public_triage.tests.test_database_management import DatabaseClient
from wp_public_triage.tests.test_parallel_collection import DeferredPages
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


class ManagedLaneResumeTests(unittest.TestCase):
    task = path_fixture.PathContinuationTests.task

    def setUp(self):
        path_fixture.PathContinuationTests.setUp(self)

    def limited_job(self):
        job = create_campaign(self.store, {"name":"Parcours fixture", "channel":"agency", "cities":["Lyon"]})
        _new_campaign(self.store,job)
        manifest = {"id":"b"*12, "version":PATH_VERSION, "state":"limited", "pages_per_site":10,
                    "groups":[{"site_ids":[self.site],"batch_id":self.parent,"state":"limited"}]}
        with self.store.transaction():
            save_paths(self.store,manifest)
            current=get_job(self.store,job["id"])
            current.update(state="limited",phase="checking_paths",path_campaigns=[{"id":manifest["id"],"state":"limited","site_ids":[self.site]}])
            _save(self.store,current)
        return job["id"],manifest["id"]

    def test_resume_creates_one_continuation_then_receives_only_remaining_pages(self):
        self.task("contact/",attempts=1)
        ident,manifest_id=self.limited_job()
        parent_before=self.store.batch(self.parent)
        api_before=self.store.api_totals()
        requested=job_action(self.store,ident,"resume")
        self.assertEqual(requested["state"],"queued")
        job_action(self.store,ident,"resume")
        current=_prepare_path_continuations(self.store,get_job(self.store,ident))
        child=_load(self.store,manifest_id)["groups"][0]["batch_id"]
        self.assertNotEqual(child,self.parent)
        self.assertEqual(current["continuation_history"][0]["batches"],[{"parent_batch_id":self.parent,"batch_id":child}])
        self.assertEqual(_prepare_path_continuations(self.store,current),current)
        page=html_page(path_fixture.URL+"contact/","<h1>Contact</h1>",fetched_at=now())
        result=run_path_check(self.store,child,collector=FakeCollector({page['requested_url']:page}),progress=lambda _:None)
        self.assertEqual(result["state"],"complete")
        self.assertEqual(self.store.batch(self.parent),parent_before)
        self.assertEqual(self.store.api_totals(),api_before)

    def test_resume_with_no_pending_work_explains_the_limit_instead_of_queueing_nothing(self):
        ident,_=self.limited_job()
        with self.assertRaisesRegex(ValueError,"Aucune page restante"):
            job_action(self.store,ident,"resume")
        self.assertEqual(get_job(self.store,ident)["state"],"limited")

    def test_lowered_ui_ceiling_rejects_an_empty_continuation_immediately(self):
        self.task('contact/')
        ident,_=self.limited_job()
        set_limits(self.store,{'max_pages_per_site':1})
        with self.assertRaisesRegex(ValueError,'plafond actuel'):
            job_action(self.store,ident,'resume')
        self.assertEqual(get_job(self.store,ident)['state'],'limited')

    def test_managed_checkpoint_yields_after_eight_pages_with_work_still_pending(self):
        pages={}
        for index in range(10):
            path=f'page-{index}/'
            self.task(path)
            pages[path_fixture.URL+path]=html_page(path_fixture.URL+path,'<h1>Page publique</h1>',fetched_at=now())
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='paused',elapsed_seconds=0 WHERE id=?",(self.parent,))
        collector=FakeCollector(pages)
        with collection_schedule(lambda _:None,pages=8):
            result=run_path_check(self.store,self.parent,collector=collector,progress=lambda _:None)
        self.assertEqual(result['state'],'paused')
        self.assertEqual(len(collector.calls),8)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=? AND state='pending'",(self.parent,))['n'],2)

    def test_continuation_page_ceiling_counts_old_urls_and_does_not_repeat_an_ancestor(self):
        self.task("contact/")
        with self.store.transaction():
            config=self.store.batch(self.parent)["config"];config['pages_per_site']=2
            self.store.db.execute('UPDATE batches SET config_json=? WHERE id=?',(json.dumps(config),self.parent))
        ident,manifest_id=self.limited_job()
        job_action(self.store,ident,"resume")
        _prepare_path_continuations(self.store,get_job(self.store,ident))
        child=_load(self.store,manifest_id)["groups"][0]["batch_id"]
        page=html_page(path_fixture.URL+"contact/",'<a href="/">Accueil</a><a href="/devis/">Devis</a>',fetched_at=now())
        run_path_check(self.store,child,collector=FakeCollector({page['requested_url']:page}),progress=lambda _:None)
        self.assertEqual([r['url'] for r in self.store.rows('SELECT url FROM tasks WHERE batch_id=?',(child,))],[page['requested_url']])

    def test_provider_request_happens_while_a_public_download_is_in_flight_with_one_slot(self):
        self.task('contact/')
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='paused',elapsed_seconds=0 WHERE id=?",(self.parent,))
        source=create_campaign(self.store,{"name":"Source en parallèle","channel":"technology","technology":"wordpress","result_limit":1})
        set_limits(self.store,{'public_http_concurrency':1})
        page=html_page(path_fixture.URL+'contact/','<h1>Contact</h1>',fetched_at=now())
        factory=DeferredPages({page['requested_url']:page},delays={page['requested_url']:.15})
        checks=[]
        outer=self
        class Client(DatabaseClient):
            def result(self,*args,**kwargs):
                outer.assertTrue(factory.active)
                outer.assertFalse(outer.store.db.in_transaction)
                checks.append('provider_during_http')
                return super().result(*args,**kwargs)
        client=Client([])
        def tick(store):
            tick_provider_lane(store,active_job_id='f'*32,client_factory=lambda _:client)
        with collection_schedule(tick,pages=1),patch('wp_public_triage.collection.start_collection',side_effect=factory):
            result=run_path_check(self.store,self.parent,progress=lambda _:None)
        self.assertEqual(checks,['provider_during_http'])
        self.assertEqual(factory.peak,1)
        self.assertEqual(result['summary']['observed_pages'],2)
        self.assertEqual(get_job(self.store,source['id'])['provider_lane']['phase'],'ready')
        self.assertEqual(get_job(self.store,source['id'])['state'],'queued')
        self.assertEqual((client.accounts,client.purchases),(1,1))

    def test_standard_wait_returns_to_the_queue_without_calling_the_public_runner(self):
        job=create_campaign(self.store,{'name':'Recherche en attente','channel':'agency','cities':['Lyon']})
        future='2099-01-01T00:00:00+00:00'
        with patch('wp_public_triage.provider_lane.prepare_provider_job',return_value={'phase':'waiting','not_before':future}), \
             patch('wp_public_triage.corpus_expansion.run_plan',side_effect=AssertionError('No blocking poll')):
            result=_dispatch(self.store,job,lambda _:object(),lambda _:None)
        self.assertEqual((result['state'],result['not_before']),('waiting',future))

    def test_global_pause_after_provider_preflight_does_not_start_public_visits(self):
        job=create_campaign(self.store,{'name':'Pause fixture','channel':'agency','cities':['Lyon']})
        with patch('wp_public_triage.provider_lane.prepare_provider_job',return_value={'phase':'paused'}), \
             patch('wp_public_triage.corpus_expansion.run_plan',side_effect=AssertionError('Paused')):
            result=_dispatch(self.store,job,lambda _:object(),lambda _:None)
        self.assertEqual(result['state'],'paused')

    def test_lane_process_confirmation_is_read_only_and_never_persisted(self):
        job={'id':'fixture','provider_lane':{'worker':{'pid':123,'process_start_ticks':456}}}
        with patch('wp_public_triage.monitoring.process_worker_probe',return_value={'confirmed_running':True}) as probe:
            public=_public(job)
        probe.assert_called_once_with(job['provider_lane']['worker'])
        self.assertTrue(public['provider_lane']['worker']['confirmed_running'])
        self.assertNotIn('confirmed_running',job['provider_lane']['worker'])

    def test_runtime_store_connection_does_not_run_maintenance_while_an_owner_is_writing(self):
        with self.store.transaction(),patch.object(Store,'purge_raw',side_effect=AssertionError('No maintenance')):
            with Store(self.store.path,maintenance=False) as runtime:
                self.assertIsNotNone(runtime.one("SELECT value FROM metadata WHERE key='schema_version'"))


if __name__=='__main__':
    unittest.main()
