"""Durable requests preserve scopes, ledgers and restart ownership."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.cli import runner_lock
from wp_public_triage.management import (
    _save, create_campaign, create_export, create_recheck, enqueue_existing_campaign,
    get_job, job_action, list_campaigns, list_exports, list_jobs,
)
from wp_public_triage.management_worker import _new_campaign, _prepare_growth, _recheck, run_once
from wp_public_triage.provider_settings import get_limits, set_limits
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_refresh import additional_parent
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


class ManagementTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        network.start()
        self.addCleanup(network.stop)

    def campaign(self, **changes):
        return create_campaign(self.store, {"name": "Pilote de fixture", "channel": "agency", "cities": ["Lyon"], **changes})

    def test_enqueue_under_legacy_runner_lock_creates_only_a_small_request(self):
        with runner_lock(self.path):
            job = self.campaign()
            self.assertEqual(job["state"], "queued")
            self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 0)
            self.assertEqual(run_once(self.path)["state"], "waiting")
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)
        self.assertEqual(get_job(self.store, job["id"])["state"], "queued")

    def test_same_idempotency_key_returns_completed_job_and_rejects_another_scope(self):
        payload = {"name": "Fixture", "cities": ["Lyon"], "channel": "agency", "idempotency_key": "retry-123"}
        first = create_campaign(self.store, payload)
        with self.store.transaction():
            first["state"] = "complete"
            _save(self.store, first)
        set_limits(self.store, {"max_gets_per_campaign": 1})
        self.assertEqual(create_campaign(self.store, payload)["id"], first["id"])
        with self.assertRaises(ValueError):
            create_campaign(self.store, {**payload, "cities": ["Paris"]})
        self.assertEqual(list_jobs(self.store)["total"], 1)

    def test_active_duplicate_scope_is_one_request_even_with_two_request_keys(self):
        first = self.campaign(idempotency_key="one")
        second = self.campaign(idempotency_key="two")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(list_jobs(self.store)["total"], 1)

    def test_scope_validation_rejects_urls_secrets_unknown_actions_and_bad_limits(self):
        for changes in ({"cities": ["https://example.com/"]}, {"cities": ["Lyon\nParis"]},
                        {"cities": []}, {"cities": ["Lyon"] * 13}, {"channel": "arbitrary"},
                        {"api_key": "PRIVATE"}, {"limits": {"max_gets": 301}},
                        {"limits": {"max_api_calls": True}}, {"idempotency_key": "../bad"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.campaign(**changes)
        self.assertEqual(list_jobs(self.store)["total"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 0)

    def test_business_request_uses_separate_city_activity_scopes_without_relations(self):
        job = self.campaign(channel="business", activity="camping", cities=["Lyon", "Paris"])
        self.assertEqual(job["payload"]["steps"], [
            {"kind": "business", "city": "Lyon", "activity": "camping"},
            {"kind": "business", "city": "Paris", "activity": "camping"}])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 0)

    def test_page_ceiling_twenty_keeps_default_five_and_accepts_explicit_deep_requests(self):
        set_limits(self.store, {"max_pages_per_site": 20})
        default = self.campaign()
        deep = self.campaign(name="Contrôle approfondi", limits={"pages_per_site": 20})
        self.assertEqual(default["payload"]["limits"]["pages_per_site"], 5)
        self.assertEqual(deep["payload"]["limits"]["pages_per_site"], 20)
        _, site = additional_parent(self.store)
        recheck = create_recheck(self.store, {"site_id": site, "mode": "paths", "limits": {"pages_per_site": 20}})
        self.assertEqual(recheck["payload"]["limits"]["pages_per_site"], 20)
        for value in (0, 21, True, "20", 20.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.campaign(limits={"pages_per_site": value})
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_lower_operator_page_ceiling_still_applies_to_defaults_and_deep_requests(self):
        set_limits(self.store, {"max_pages_per_site": 3})
        self.assertEqual(self.campaign()["payload"]["limits"]["pages_per_site"], 3)
        with self.assertRaises(ValueError):
            self.campaign(limits={"pages_per_site": 4})

    def test_job_pause_resume_cancel_never_erases_underlying_work(self):
        job = self.campaign()
        before = job["payload"]
        self.assertEqual(job_action(self.store, job["id"], "pause")["state"], "paused")
        self.assertEqual(job_action(self.store, job["id"], "resume")["state"], "queued")
        self.assertEqual(job_action(self.store, job["id"], "cancel")["state"], "cancelled")
        self.assertEqual(get_job(self.store, job["id"])["payload"], before)
        with self.assertRaises(ValueError):
            job_action(self.store, job["id"], "resume")

    def test_pause_requested_during_checkpoint_is_not_lost_by_worker_save(self):
        job = self.campaign()
        def dispatch(store, current, client, progress):
            with Store(self.path) as other:
                paused = job_action(other, current["id"], "pause")
                self.assertEqual(paused["state"], "pausing")
            progress("Untrusted source ignored")
            return {"state": "paused", "campaign_id": "abc"}
        result = run_once(self.path, dispatch=dispatch)
        self.assertEqual(result["state"], "paused")
        saved = get_job(self.store, job["id"])
        self.assertEqual(saved["checkpoints"], 1)
        self.assertNotIn("Untrusted source", dumps(saved))

    def test_interruption_and_stale_running_request_resume_same_identity(self):
        job = self.campaign()
        def interrupt(*_):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_once(self.path, dispatch=interrupt)
        self.assertEqual(get_job(self.store, job["id"])["state"], "interrupted")
        job_action(self.store, job["id"], "resume")
        result = run_once(self.path, dispatch=lambda *_: {"state": "complete"})
        self.assertEqual(result["id"], job["id"])
        self.assertEqual(result["state"], "complete")
        again = self.campaign(idempotency_key="new-generation")
        with self.store.transaction():
            again["state"] = "running"
            _save(self.store, again)
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "complete"})["id"], again["id"])

    def test_separate_worker_lock_never_recovers_a_live_web_worker_request(self):
        job = self.campaign()
        with runner_lock(str(self.path) + ".management-worker"):
            result = run_once(self.path, dispatch=lambda *_: self.fail("Concurrent worker"))
        self.assertFalse(result["worked"])
        self.assertEqual(get_job(self.store, job["id"])["state"], "queued")

    def test_maintenance_interruption_resumes_automatically_but_human_pause_does_not(self):
        job = self.campaign()
        with self.assertRaises(KeyboardInterrupt):
            run_once(self.path, dispatch=lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        self.assertEqual(get_job(self.store, job["id"])["state"], "interrupted")
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "paused"})["id"], job["id"])
        job_action(self.store, job["id"], "pause")
        self.assertEqual(run_once(self.path, dispatch=lambda *_: self.fail("Human pause"))["state"], "idle")

    def test_daily_deferred_limit_preserves_job_and_waits_until_due_or_explicit_resume(self):
        from wp_public_triage.provider_settings import OperatorLimitDeferred
        job = self.campaign()
        def defer(*_):
            raise OperatorLimitDeferred("Local daily limit")
        self.assertEqual(run_once(self.path, dispatch=defer)["state"], "waiting")
        saved = get_job(self.store, job["id"])
        self.assertIsNone(saved["error"])
        self.assertGreater(datetime.fromisoformat(saved["not_before"]), datetime.now(timezone.utc))
        self.assertEqual(run_once(self.path, dispatch=lambda *_: self.fail("Not due"))["state"], "idle")
        job_action(self.store, job["id"], "resume")
        self.assertNotIn("not_before", get_job(self.store, job["id"]))
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "complete"})["id"], job["id"])

    def test_checkpoint_waiting_date_is_retained_and_can_be_resumed_explicitly(self):
        job = self.campaign()
        retry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "waiting", "not_before": retry})["state"], "waiting")
        retained = get_job(self.store, job["id"])
        self.assertEqual(retained["not_before"], retry)
        self.assertEqual(run_once(self.path, dispatch=lambda *_: self.fail("Before due date"))["state"], "idle")
        job_action(self.store, job["id"], "resume")
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "complete"})["state"], "complete")

    def test_invalid_checkpoint_date_is_an_explicit_error_instead_of_an_endless_wait(self):
        job = self.campaign()
        self.assertEqual(run_once(self.path, dispatch=lambda *_: {"state": "waiting", "not_before": "not-a-date"})["state"], "error")
        self.assertEqual(get_job(self.store, job["id"])["state"], "error")
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_exports_remain_possible_during_global_pause_or_external_collection(self):
        self.campaign()
        export = create_export(self.store, {"scope": "all"})
        with runner_lock(self.path):
            result = run_once(self.path, dispatch=lambda store, job, *_: {"state": "complete", "kind": job["kind"]})
        self.assertEqual(result["id"], export["id"])
        self.assertEqual(result["result"]["kind"], "export")
        set_limits(self.store, {"paused": True})
        self.assertEqual(run_once(self.path)["state"], "paused")
        export2 = create_export(self.store, {"scope": "all"})
        result = run_once(self.path, dispatch=lambda *_: {"state": "complete"})
        self.assertEqual(result["id"], export2["id"])

    def test_new_campaign_gets_fresh_parent_and_group_budget_without_touching_old_parent(self):
        from wp_public_triage.campaigns import campaign_configuration
        old = self.store.create_batch(campaign_configuration(["Lyon"]))
        config = self.store.batch(old)["config"]
        job = self.campaign(limits={"max_gets": 11, "max_seconds": 30, "max_api_calls": 20})
        plan_id = _new_campaign(self.store, job)
        self.assertEqual(_new_campaign(self.store, get_job(self.store, job["id"])), plan_id)
        manifest = json.loads(self.store.one("SELECT value FROM metadata WHERE key=?", ("corpus_expansion:" + plan_id,))["value"])
        child = manifest["steps"][0]["batch_id"]
        self.assertNotEqual(child, old)
        fresh = self.store.batch(child)["config"]
        self.assertEqual((fresh["max_gets"], fresh["max_seconds"]), (11, 30))
        self.assertEqual((fresh["managed_campaign_id"], fresh["managed_api_call_allowance"]), (plan_id, 20))
        self.assertEqual(self.store.batch(old)["config"], config)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(manifest["steps"][1]["from_step"], 0)

    def test_operator_decrease_before_start_clamps_new_campaign_only(self):
        job = self.campaign(limits={"max_gets": 100})
        set_limits(self.store, {"max_gets_per_campaign": 10})
        plan_id = _new_campaign(self.store, job)
        saved = get_job(self.store, job["id"])
        self.assertEqual(saved["effective_limits"]["max_gets"], 10)
        self.assertEqual(saved["payload"]["limits"]["max_gets"], 100)

    def test_recheck_queues_only_existing_identity_not_an_arbitrary_url(self):
        _, site_id = additional_parent(self.store)
        before = self.store.one("SELECT COUNT(*) n FROM batches")["n"]
        job = create_recheck(self.store, {"site_id": site_id, "mode": "paths"})
        self.assertEqual(job["payload"]["site_id"], site_id)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], before)
        for payload in ({"site_id": site_id, "url": "https://unknown.example/"},
                        {"site_id": site_id, "mode": "security"}, {"site_id": True}, {"site_id": 9999}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                create_recheck(self.store, payload)

    def test_source_only_agency_recheck_adds_one_observation_without_client_attribution(self):
        parent, _ = additional_parent(self.store)
        origin = self.store.one("SELECT t.*,a.site_id FROM tasks t JOIN organizations a ON a.id=t.agency_id WHERE t.batch_id=? AND t.kind='agency'", (parent,))
        job = create_recheck(self.store, {"site_id": origin["site_id"], "mode": "paths"})
        history = {table: self.store.rows("SELECT * FROM " + table) for table in ("claims", "relations", "reviews", "business_targets")}
        collector = FakeCollector({origin["url"]: html_page(origin["url"], '<h1>Erreur critique</h1><meta name="generator" content="WordPress">', fetched_at=now(), status=500)})
        with patch("wp_public_triage.management_worker.collect_page", collector):
            result = _recheck(self.store, job, lambda _: None)
        self.assertEqual(collector.calls, [origin["url"]])
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["scope"], "known_source_entry")
        self.assertEqual(self.store.batch(result["batch_id"])["source"], "source_check")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=?", (result["batch_id"],))["n"], 1)
        new = self.store.one("SELECT t.kind,o.page_json FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=?", (result["batch_id"],))
        self.assertEqual(new["kind"], "agency")
        self.assertEqual(json.loads(new["page_json"])["status"], 500)
        for table, values in history.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), values)
        # A completed source child is reused; it does not manufacture a revisit.
        with patch("wp_public_triage.management_worker.collect_page", side_effect=AssertionError("Already observed")):
            _recheck(self.store, get_job(self.store, job["id"]), lambda _: None)

    def test_unobserved_site_recheck_never_guesses_a_root_url_or_leaves_a_partial_child(self):
        with self.store.transaction():
            site_id = self.store.site("https://unobserved.example/")
        job = create_recheck(self.store, {"site_id": site_id})
        before = self.store.one("SELECT COUNT(*) n FROM batches")["n"]
        with self.assertRaises(ValueError):
            _recheck(self.store, job, lambda _: None)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], before)

    def test_existing_research_manifest_is_referenced_not_executed_as_a_file(self):
        key = "research:synthetic"
        manifest = {"id": "synthetic", "state": "interrupted", "steps": [{"kind": "paths", "id": "fixture", "state": "pending"}]}
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata VALUES (?,?)", (key, dumps(manifest)))
        job = enqueue_existing_campaign(self.store, key)
        self.assertEqual(job["kind"], "research")
        self.assertEqual(job["payload"]["metadata_key"], key)
        self.assertEqual(enqueue_existing_campaign(self.store, key)["id"], job["id"])
        self.assertEqual(json.loads(self.store.one("SELECT value FROM metadata WHERE key=?", (key,))["value"]), manifest)
        self.assertEqual(list_campaigns(self.store)["campaigns"][0]["job_id"], job["id"])

    def test_research_readoption_after_maintenance_interruption_keeps_one_job(self):
        key = "research:restart"
        manifest = {"id": "restart", "state": "pending", "steps": [
            {"kind": "paths", "id": "existing-child", "state": "pending"}],
            "limits": {"max_gets": 17}, "excluded_auto_path_site_ids": [12]}
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata VALUES (?,?)", (key, dumps(manifest)))
        original = enqueue_existing_campaign(self.store, key)
        with self.assertRaises(KeyboardInterrupt):
            run_once(self.path, dispatch=lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        interrupted = get_job(self.store, original["id"])
        self.assertEqual((interrupted["state"], interrupted["requested_state"]),
                         ("interrupted", "running"))

        # Startup adopts the plan before run_once recovers interrupted jobs.
        adopted = enqueue_existing_campaign(self.store, key)
        self.assertEqual(adopted, interrupted)
        self.assertEqual(list_jobs(self.store)["total"], 1)
        resumed = run_once(self.path, dispatch=lambda *_: {"state": "complete"})
        self.assertEqual((resumed["id"], resumed["state"]), (original["id"], "complete"))
        self.assertEqual(json.loads(self.store.one("SELECT value FROM metadata WHERE key=?", (key,))["value"]), manifest)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)

    def test_research_readoption_preserves_human_pause(self):
        key = "research:human-pause"
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata VALUES (?,?)", (key, dumps({"state": "pending", "steps": []})))
        job = enqueue_existing_campaign(self.store, key)
        job_action(self.store, job["id"], "pause")
        paused = get_job(self.store, job["id"])
        self.assertEqual(enqueue_existing_campaign(self.store, key), paused)
        self.assertEqual(list_jobs(self.store)["total"], 1)
        self.assertEqual(run_once(self.path, dispatch=lambda *_: self.fail("Human pause"))["state"], "idle")

    def test_research_dispatch_passes_a_lazy_provider_factory_for_free_checkpoints(self):
        key = "research:lazy"
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata VALUES (?,?)", (key, dumps({"state": "pending", "steps": []})))
        job = enqueue_existing_campaign(self.store, key)
        factory = lambda *_: self.fail("Free checkpoint must not read credentials")
        with patch("wp_public_triage.research_runner.run_checkpoint", return_value={"state": "paused"}) as run:
            result = run_once(self.path, client_factory=factory)
        self.assertEqual(result["id"], job["id"])
        self.assertIs(run.call_args.kwargs["client_factory"], factory)
        self.assertNotIn("client", run.call_args.kwargs)

    def test_expansion_growth_dispatch_runs_without_provider_credentials(self):
        from wp_public_triage.corpus_expansion import create_plan
        parent, _ = additional_parent(self.store)
        plan_id = create_plan(self.store, [{"kind": "grow", "parent": parent}])
        job = enqueue_existing_campaign(self.store, plan_id)
        with patch("wp_public_triage.corpus_expansion.run_plan", return_value={"state": "complete", "steps": [{"state": "complete"}]}) as run, \
                patch("wp_public_triage.research_runner.update_reports", return_value={"summary": {"count": 0}}):
            result = run_once(self.path, client_factory=lambda *_: self.fail("No paid step"))
        self.assertEqual(result["id"], job["id"])
        self.assertIsNone(run.call_args.kwargs["client"])

    def test_unexpected_exception_message_does_not_leak_a_secret_into_job_status(self):
        job = self.campaign()
        with patch("wp_public_triage.management_worker._dispatch", side_effect=RuntimeError("PRIVATE_CREDENTIAL_VALUE")):
            result = run_once(self.path)
        self.assertEqual(result["state"], "error")
        self.assertNotIn("PRIVATE_CREDENTIAL_VALUE", dumps(get_job(self.store, job["id"])))

    def test_readonly_views_never_write_or_acquire_collector_lock(self):
        self.campaign()
        create_export(self.store, {"scope": "all"})
        before = self.store.db.total_changes
        with Store(self.path, readonly=True) as read:
            with patch("wp_public_triage.cli.runner_lock", side_effect=AssertionError("GET lock")):
                self.assertEqual(list_jobs(read)["total"], 2)
                self.assertEqual(list_exports(read)["total"], 1)
                self.assertEqual(list_campaigns(read)["total"], 1)
        self.assertEqual(self.store.db.total_changes, before)


if __name__ == "__main__":
    unittest.main()
