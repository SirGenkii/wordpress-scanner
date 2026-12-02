"""One provider-only lane overlaps HTTP without a second campaign owner."""
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.dataforseo import ProviderError, database_search_cost
from wp_public_triage.database_discovery import database_query_key
from wp_public_triage.management import _save, create_campaign, get_job, job_action
from wp_public_triage.management_worker import _new_campaign
from wp_public_triage.provider_lane import _record, prepare_provider_job, tick_provider_lane
from wp_public_triage.provider_settings import set_limits
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store


class Client:
    timeout = 30

    def __init__(self):
        self.accounts = self.posts = self.polls = self.reads = self.live = 0
        self.ready = False
        self.fail = None
        self.on_live = None
        self.task_ids = []

    def account(self):
        self.accounts += 1
        return {"cost_usd": "0", "balance_usd": "10", "rate_limits": {}, "cost_limits": {}}

    def submit_search(self, query, **options):
        self.posts += 1
        if self.fail:
            raise self.fail
        task = f"00000000-0000-0000-0000-{self.posts:012d}"
        self.task_ids.append(task)
        return {"state": "submitted", "cost_usd": "0.0006", "task_id": task}

    def pending_tasks_ready(self):
        self.polls += 1
        return {"cost_usd": "0", "task_ids": self.task_ids if self.ready else []}

    def get_search(self, task_id, **options):
        self.reads += 1
        return {"cost_usd": "0", "state": "done", "items": [{"url": "https://source.example/", "title": "Source", "type": "organic"}]}

    def domains_by_technology(self, technology, *, limit, country):
        self.live += 1
        if self.fail:
            raise self.fail
        if self.on_live:
            self.on_live()
        return {"state": "done", "cost_usd": str(database_search_cost("technology", limit)),
                "items": [{"url": "https://candidate.example/", "title": "Entreprise", "type": "organic"}]}


class ProviderLaneTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        self.client = Client()
        self.factory_calls = 0
        self.clock = datetime.now(timezone.utc)
        clock = patch("wp_public_triage.provider_lane._clock", side_effect=lambda: self.clock)
        clock.start(); self.addCleanup(clock.stop)
        network = patch("socket.create_connection", side_effect=AssertionError("No live network"))
        network.start(); self.addCleanup(network.stop)

    def factory(self, path):
        self.factory_calls += 1
        self.assertFalse(self.store.db.in_transaction)
        return self.client

    def campaign(self, *, source="technology", **changes):
        payload = ({"channel": "technology", "technology": "wordpress", "result_limit": 5}
                   if source == "technology" else {"channel": "profile", "profile": "sector", "activity": "traiteur"})
        return create_campaign(self.store, {"name": "Fixture " + source, **payload, **changes})

    def prepare(self, job):
        return prepare_provider_job(self.store, job["id"], client_factory=self.factory)

    def tick(self, active="another-owned-job"):
        return tick_provider_lane(self.store, active_job_id=active, client_factory=self.factory)

    def assert_no_site_collection(self):
        for table in ("http_calls", "observations", "tasks", "relations", "technical_analyses"):
            self.assertEqual(self.store.one("SELECT COUNT(*) n FROM " + table)["n"], 0, table)

    def test_live_prepare_uses_shared_ledger_without_collecting_or_owning_the_job(self):
        job = self.campaign()
        result = self.tick()
        self.assertEqual((result["phase"], result["job_id"]), ("ready", job["id"]))
        self.assertEqual((self.client.accounts, self.client.live), (1, 1))
        current = get_job(self.store, job["id"])
        self.assertEqual((current["state"], current["requested_state"]), ("queued", "running"))
        self.assertEqual(current["provider_lane"]["ready_batch_ids"], [result["batch_id"]])
        self.assertEqual(self.store.api_totals()["committed_microusd"], 18000)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM discoveries")["n"], 1)
        self.assert_no_site_collection()
        self.assertEqual(self.tick()["phase"], "idle")
        self.assertEqual((self.client.accounts, self.client.live), (1, 1))

    def test_ui_pause_committed_just_before_lane_write_is_not_overwritten(self):
        job=self.campaign()
        original_transaction=self.store.transaction
        with Store(self.store.path,maintenance=False) as ui:
            @contextmanager
            def after_ui_pause():
                job_action(ui,job['id'],'pause')
                with original_transaction():
                    yield
            with patch.object(self.store,'transaction',side_effect=after_ui_pause):
                _record(self.store,job['id'],None,{'phase':'ready'})
        current=get_job(self.store,job['id'])
        self.assertEqual((current['state'],current['requested_state']),('paused','paused'))
        self.assertEqual(current['provider_lane']['phase'],'ready')

    def test_standard_submission_returns_a_due_date_without_polling_or_sleeping(self):
        job = self.campaign(source="standard")
        with patch("time.sleep", side_effect=AssertionError("Provider lane must not sleep")):
            result = self.prepare(job)
        self.assertEqual(result["phase"], "waiting")
        self.assertIsNotNone(result["not_before"])
        self.assertEqual((self.client.accounts, self.client.posts, self.client.polls, self.client.reads), (1, 1, 0, 0))
        totals = self.store.api_totals()
        self.assertEqual(self.prepare(job)["phase"], "waiting")
        self.assertEqual(self.store.api_totals(), totals)
        self.assert_no_site_collection()

    def test_standard_polls_once_per_cadence_and_materializes_received_results(self):
        job = self.campaign(source="standard")
        self.prepare(job)
        self.clock += timedelta(seconds=121)
        self.assertEqual(self.prepare(job)["phase"], "waiting")
        self.assertEqual(self.client.polls, 1)
        self.assertEqual(self.prepare(job)["phase"], "waiting")
        self.assertEqual(self.client.polls, 1)
        self.clock += timedelta(seconds=121)
        self.client.ready = True
        self.assertEqual(self.prepare(job)["phase"], "ready")
        self.assertEqual((self.client.posts, self.client.polls, self.client.reads), (1, 2, 1))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM discoveries")["n"], 1)
        self.assert_no_site_collection()

    def test_foreground_running_job_can_prepare_its_provider_phase(self):
        job = self.campaign()
        with self.store.transaction():
            job["state"] = "running"; _save(self.store, job)
        self.assertEqual(self.prepare(job)["phase"], "ready")
        self.assertEqual(get_job(self.store, job["id"])["state"], "running")

    def test_due_waiting_job_can_be_read_during_another_jobs_public_visit(self):
        job = self.campaign(source="standard")
        initial = self.prepare(job)
        with self.store.transaction():
            current = get_job(self.store, job["id"])
            current.update(state="waiting", not_before=initial["not_before"])
            _save(self.store, current)
        before = self.store.api_totals()
        self.assertEqual(self.tick()["phase"], "idle")
        self.assertEqual(self.prepare(job)["phase"], "not_required")
        self.assertEqual(self.store.api_totals(), before)
        self.clock += timedelta(seconds=121)
        self.client.ready = True
        result = self.tick()
        self.assertEqual((result["phase"], result["job_id"]), ("ready", job["id"]))
        self.assertEqual((self.client.posts, self.client.polls, self.client.reads), (1, 1, 1))
        current = get_job(self.store, job["id"])
        self.assertEqual(current["state"], "waiting")
        self.assertEqual(current["not_before"], initial["not_before"])
        self.assertIn(result["batch_id"], current["provider_lane"]["ready_batch_ids"])
        self.assert_no_site_collection()

    def test_legacy_serp_live_is_left_to_the_foreground_connector(self):
        job = self.campaign(source="standard")
        batch_id = self.store.create_batch(configuration(search_mode="live"))
        with patch("wp_public_triage.provider_lane._next_batch", return_value=self.store.batch(batch_id)):
            result = self.prepare(job)
        self.assertEqual(result, {"phase": "not_required", "batch_id": batch_id, "worked": False})
        self.assertEqual(self.factory_calls, 0)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertNotIn("provider_lane", get_job(self.store, job["id"]))
        self.assert_no_site_collection()

    def test_active_job_paused_jobs_and_global_pause_do_not_receive_side_calls(self):
        job = self.campaign()
        self.assertEqual(self.tick(job["id"])["phase"], "idle")
        with self.store.transaction():
            job["requested_state"] = "paused"; _save(self.store, job)
        self.assertEqual(self.tick()["phase"], "idle")
        set_limits(self.store, {"paused": True})
        self.assertEqual(self.tick()["phase"], "paused")
        self.assertEqual(self.factory_calls, 0)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_transaction_guard_and_active_source_skip_before_provider_access(self):
        job = self.campaign()
        plan = _new_campaign(self.store, job)
        from wp_public_triage.corpus_expansion import report
        batch = report(self.store, plan)["steps"][0]["batch_id"]
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET active_started_at=1 WHERE id=?", (batch,))
        self.assertEqual(self.prepare(job)["phase"], "busy")
        with self.store.transaction():
            with self.assertRaises(ValueError):
                self.tick()
        self.assertEqual(self.factory_calls, 0)

    def test_uncertain_live_or_standard_post_is_retained_and_never_reposted(self):
        for source in ("technology", "standard"):
            with self.subTest(source=source):
                job = self.campaign(source=source, name="Unknown " + source)
                self.client.fail = ProviderError("Response lost", indeterminate=True)
                result = self.prepare(job)
                self.assertEqual(result["phase"], "error")
                before = self.store.api_totals()
                calls = (self.client.live, self.client.posts, self.factory_calls)
                self.assertEqual(self.prepare(job)["phase"], "error")
                self.assertEqual(self.store.api_totals(), before)
                self.assertEqual((self.client.live, self.client.posts, self.factory_calls), calls)
                last = self.store.one("SELECT state,actual_microusd FROM api_calls WHERE batch_id=? ORDER BY id DESC LIMIT 1", (result["batch_id"],))
                self.assertEqual(last["state"], "indeterminate")
                self.assertIsNone(last["actual_microusd"])

    def test_daily_limit_is_info_for_the_source_and_does_not_modify_main_job(self):
        job = self.campaign()
        set_limits(self.store, {"daily_api_usd": "0.001"})
        result = self.prepare(job)
        self.assertEqual(result["phase"], "deferred")
        self.assertTrue(result["not_before"])
        self.assertEqual((self.client.accounts, self.client.live), (0, 0))
        self.assertEqual(get_job(self.store, job["id"])["state"], "queued")
        self.assert_no_site_collection()

    def test_account_cadence_defers_instead_of_finishing_a_source_as_limited(self):
        job = self.campaign()
        for index in range(6):
            batch = self.store.create_batch(configuration(),source="import")
            call, _ = self.store.reserve_api(batch,"account","account","0")
            self.store.finish_api(call["id"],result={"cost_usd":"0", "balance_usd":"10", "rate_limits":{}})
        before = self.store.api_totals()
        result = self.prepare(job)
        self.assertEqual(result["phase"], "waiting")
        self.assertEqual(result["reason_code"], "account_cadence")
        self.assertTrue(result["not_before"])
        self.assertEqual(self.store.api_totals(), before)
        self.assertEqual((self.client.accounts,self.client.live),(0,0))
        self.assertEqual(get_job(self.store,job["id"])["state"], "queued")

    def test_ui_cancel_during_call_is_preserved_when_receipt_is_recorded(self):
        job = self.campaign()
        def cancel():
            current = get_job(self.store, job["id"])
            self.assertEqual(current["provider_lane"]["phase"], "preparing")
            self.assertIsInstance(current["provider_lane"]["worker"]["pid"], int)
            current.update(state="cancelled", requested_state="cancelled")
            with self.store.transaction():
                _save(self.store, current)
        self.client.on_live = cancel
        self.assertEqual(self.prepare(job)["phase"], "ready")
        current = get_job(self.store, job["id"])
        self.assertEqual((current["state"], current["requested_state"]), ("cancelled", "cancelled"))
        self.assertEqual(current["provider_lane"]["phase"], "ready")

    def test_completed_live_receipt_is_restored_without_credentials_after_checkpoint_loss(self):
        from wp_public_triage.corpus_expansion import report
        job = self.campaign()
        plan = _new_campaign(self.store, job)
        batch = report(self.store, plan)["steps"][0]["batch_id"]
        config = self.store.batch(batch)["config"]
        call, _ = self.store.reserve_api(batch, "technology", database_query_key(config), "0.018")
        self.store.finish_api(call["id"], result={"state":"done", "cost_usd":"0.018", "items":[{"url":"https://restored.example/", "title":"Restored"}]})
        before = self.store.api_totals()
        with patch.object(self, "factory", side_effect=AssertionError("Cached receipt needs no key")):
            self.assertEqual(self.prepare(job)["phase"], "ready")
        self.assertEqual(self.store.api_totals(), before)
        discovery = self.store.one("SELECT observed_at,api_call_id FROM discoveries WHERE batch_id=?", (batch,))
        self.assertEqual(discovery["api_call_id"], call["id"])
        self.assertEqual(discovery["observed_at"], call["created_at"])
        self.assert_no_site_collection()

    def test_completed_standard_read_is_restored_with_original_date_before_any_cadence_or_key(self):
        job = self.campaign(source="standard")
        initial = self.prepare(job)
        batch = initial["batch_id"]
        task = self.client.task_ids[0]
        call, _ = self.store.reserve_api(batch,"search_result",task,"0")
        self.store.finish_api(call["id"], result={"state":"done", "cost_usd":"0", "items":[{"url":"https://cached-standard.example/", "title":"Cached"}]})
        original_date = "2026-01-01T10:00:00+00:00"
        with self.store.transaction():
            self.store.db.execute("UPDATE api_calls SET created_at=? WHERE id=?", (original_date,call["id"]))
        before = self.store.api_totals()
        with patch.object(self, "factory", side_effect=AssertionError("Cached receipt needs no key")):
            self.assertEqual(self.prepare(job)["phase"], "ready")
        self.assertEqual(self.store.api_totals(), before)
        discovery = self.store.one("SELECT observed_at FROM discoveries WHERE batch_id=?", (batch,))
        self.assertEqual(discovery["observed_at"], original_date)
        self.assertIsNone(get_job(self.store,job["id"])["provider_lane"]["not_before"])
        self.assert_no_site_collection()

    def test_unexpected_post_exception_keeps_reservation_indeterminate(self):
        job = self.campaign()
        self.client.fail = RuntimeError("Private failure details")
        result = self.prepare(job)
        self.assertEqual(result["phase"], "error")
        self.assertNotIn("Private failure details", result["reason"])
        call = self.store.one("SELECT state,actual_microusd FROM api_calls WHERE batch_id=? AND operation='technology'", (result["batch_id"],))
        self.assertEqual(call, {"state": "indeterminate", "actual_microusd": None})


if __name__ == "__main__":
    unittest.main()
