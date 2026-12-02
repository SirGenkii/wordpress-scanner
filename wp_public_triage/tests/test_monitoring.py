"""Monitoring is bounded observation of work, never a collector or a review."""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.monitoring import (agent_brief, monitor_snapshot, observation_detail,
                                         process_worker_probe, review_queue, MAX_BRIEF_BYTES)
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store, dumps


NOW = datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)
DATE = NOW.isoformat(timespec="seconds")
LIVE = lambda _: {"confirmed_running": True, "pid": 123, "source": "fixture"}
DEAD = lambda _: {"confirmed_running": False, "pid": 123, "source": "fixture"}
UNKNOWN = lambda _: {"confirmed_running": None, "source": "fixture"}


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "triage.sqlite3"
        with Store(self.path) as s:
            self.batch = s.create_batch(configuration(), source="import")
            self.agency = s.agency("https://agency.example/", "Fixture agency")
            self.plan = {"id": "fixture-plan", "state": "running", "created_at": DATE,
                         "updated_at": DATE, "current": {"kind": "public_paths", "id": self.batch},
                         "worker": {"pid": 123, "process_start_ticks": 42, "phase": "checking_paths",
                                    "phase_started_at": DATE, "updated_at": DATE},
                         "last_inventory_at": DATE,
                         "last_inventory": {"count": 4, "eligible_wordpress_sites": 20,
                                            "checked_wordpress_sites": 8, "unchecked_wordpress_sites": 12},
                         "steps": [{"kind": "expansion", "id": "region", "state": "paused"}],
                         "priority_queue": [{"kind": "public_paths", "id": self.batch, "state": "running"}],
                         "large_wave_20261129": {"new_queries": 78,
                                                 "waves": [{"id": "region", "label": "Région fixture", "query_count": 78}]},
                         "large_wave_latest": {"at": DATE, "planned_queries": 78,
                                               "submitted_queries": 78, "retrieved_queries": 78,
                                               "search_results": 733,
                                               "waves": [{"id": "region", "submitted_queries": 78,
                                                          "retrieved_queries": 78, "search_results": 733}]}}
            self._save(s)
            s.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)",
                         ("corpus_expansion:region", dumps({"state": "paused", "steps": [
                             {"kind": "search", "state": "complete", "batch_id": self.batch},
                             {"kind": "grow", "state": "pending", "batch_id": None}]})))
            s.db.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def _save(self, s):
        s.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     ("research:fixture", dumps(self.plan)))
        s.db.commit()

    def _observation(self, s, number=0):
        url = f"https://client.example/page-{number}/"
        tid = s.enqueue(self.batch, self.agency, url, "client")
        s.db.execute("UPDATE tasks SET state='done',updated_at=? WHERE id=?", (DATE, tid))
        oid = s.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                            (tid, DATE, dumps({"status": 500, "sha256": "a" * 64, "final_url": url,
                                               "text": "RAW HTML NEVER IN A MONITOR"}), "{}",
                             (NOW + timedelta(days=30)).isoformat())).lastrowid
        s.db.commit()
        return oid

    def _analysis(self, s, oid, *, channel="p", flag=True, code="http_server_error", summary="Page de devis en erreur", version="fixture-1"):
        tables = {"p": "path_analyses", "f": "front_analyses", "s": "source_analyses"}
        front = {"triage": {"state": "needs_review" if flag else "no_signal"},
                 "public_state": {"status": 500},
                 "findings": [{"code": code, "summary": summary, "evidence": [
                     {"kind": "http_status", "locator": "response/status", "value": "500"}]}] if flag else []}
        data = front if channel == "f" else {"front": front, "technical": {
            "cms": {"state": "detected", "name": "WordPress", "evidence": []}}}
        ident = s.db.execute("INSERT INTO " + tables[channel] + "(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                            (oid, version, DATE, dumps(data))).lastrowid
        s.db.commit()
        return ident

    def _managed_job(self, s, number=1, **changes):
        ident = f"{number:032x}"
        job = {"id": ident, "version": "management-1", "kind": "campaign", "name": "Campagne web de fixture",
               "state": "queued", "created_at": DATE, "updated_at": DATE, "finished_at": None,
               "started_at": DATE, "worker": None, "payload": {"password": "PRIVATE_PAYLOAD_NEVER_IN_MONITOR"}}
        job.update(changes)
        s.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     ("management_job:" + ident, dumps(job)))
        s.db.commit()
        return job

    def _remove_legacy(self, s):
        s.db.execute("DELETE FROM metadata WHERE key LIKE 'research:%'")
        s.db.commit()

    def snapshot(self, **kwargs):
        with Store(self.path, readonly=True) as s:
            return monitor_snapshot(s, as_of=NOW, worker_probe=LIVE, **kwargs)

    def brief(self, **kwargs):
        with Store(self.path, readonly=True) as s:
            return agent_brief(s, as_of=NOW, worker_probe=LIVE, **kwargs)

    def test_received_searches_are_separate_from_incomplete_analysis(self):
        result = self.snapshot()
        self.assertEqual(result["progress"]["search"]["retrieved"], 78)
        self.assertEqual(result["progress"]["analysis"]["checked_sites"], 8)
        self.assertEqual(result["waves"][0]["state"], "paused")
        self.assertEqual(result["waves"][0]["steps_finished"], 1)
        self.assertEqual(result["state"], "running")
        self.assertFalse(result["terminal"])

    def _running_task(self, store, url, batch=None):
        batch = batch or self.batch
        task = store.enqueue(batch, self.agency, url, "site_page")
        store.db.execute("UPDATE tasks SET state='running',updated_at=? WHERE id=?", (DATE, task))
        store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (NOW.timestamp(), batch))
        return task

    def _parallel_limit(self, store, value=2):
        store.db.execute("INSERT INTO metadata(key,value) VALUES ('operator_limits',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (dumps({"public_http_concurrency": value}),))

    def test_current_lists_two_real_tasks_separately_from_last_received_observation(self):
        with Store(self.path) as store:
            first = self._running_task(store, "https://first.example/contact/")
            second = self._running_task(store, "https://second.example/devis/")
            self._parallel_limit(store)
            last = self._observation(store, 3)
        current = self.snapshot()["current"]
        self.assertEqual(current["active_task_count"], 2)
        self.assertEqual(current["active_site_count"], 2)
        self.assertEqual(current["concurrency_limit"], 2)
        self.assertEqual({t["task_id"] for t in current["active_tasks"]}, {first, second})
        self.assertEqual(current["last_observation"]["observation_id"], last)
        self.assertNotIn(current["last_observation"]["task_id"], {first, second})
        self.assertIn(current["url"], {t["url"] for t in current["active_tasks"]})
        self.assertNotIn("RAW HTML NEVER", json.dumps(current))

    def test_configured_two_slots_does_not_invent_a_second_active_page(self):
        with Store(self.path) as store:
            first = self._running_task(store, "https://first.example/contact/")
            self._parallel_limit(store)
            store.db.commit()
        current = self.snapshot()["current"]
        self.assertEqual(current["active_task_count"], 1)
        self.assertEqual(current["active_site_count"], 1)
        self.assertEqual(current["concurrency_limit"], 2)
        with Store(self.path) as store:
            store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (first,))
            store.db.commit()
        current = self.snapshot()["current"]
        self.assertEqual(current["active_tasks"], [])
        self.assertEqual(current["active_task_count"], 0)
        self.assertEqual(current["concurrency_limit"], 2)
        self.assertIsNone(current["last_observation"])

    def test_paused_group_manifest_uses_its_running_child_not_an_unrelated_stale_batch(self):
        with Store(self.path) as store:
            stale = store.create_batch(configuration(), source="import")
            self._running_task(store, "https://stale.example/", stale)
            current_task = self._running_task(store, "https://current.example/")
            store.db.execute("UPDATE batches SET active_started_at=? WHERE id=?", (NOW.timestamp() + 1000, stale))
            store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", ("anomaly_campaign:owned", dumps({
                "state": "paused", "groups": [{"batch_id": self.batch, "state": "paused"}]})))
            self.plan["current"] = {"kind": "paths", "id": "owned"}
            self._save(store)
        current = self.snapshot()["current"]
        self.assertEqual(current["batch_id"], self.batch)
        self.assertEqual(current["state"], "running")
        self.assertEqual([t["task_id"] for t in current["active_tasks"]], [current_task])
        self.assertNotIn("stale.example", json.dumps(current))

    def test_unconfirmed_worker_never_marks_recorded_running_tasks_as_active(self):
        with Store(self.path) as store:
            self._running_task(store, "https://first.example/")
            self._parallel_limit(store)
            store.db.commit()
        with Store(self.path, readonly=True) as store:
            current = monitor_snapshot(store, as_of=NOW, worker_probe=DEAD)["current"]
        self.assertEqual(current["counts"]["running"], 1)
        self.assertEqual(current["active_tasks"], [])
        self.assertEqual(current["active_task_count"], 0)

    def test_current_task_list_is_bounded_and_www_does_not_create_an_extra_site(self):
        with Store(self.path) as store:
            for url in ["https://first.example/", "https://www.first.example/contact/",
                        "https://third.example/", "https://fourth.example/", "https://fifth.example/"]:
                self._running_task(store, url)
            store.db.commit()
        current = self.snapshot()["current"]
        self.assertEqual(len(current["active_tasks"]), 4)
        self.assertEqual(current["active_task_count"], 4)
        self.assertTrue(current["active_tasks_truncated"])
        self.assertEqual(current["counts"]["running"], 5)
        with Store(self.path) as store:
            store.db.execute("UPDATE tasks SET state='done' WHERE url='https://fifth.example/'")
            store.db.commit()
        self.assertEqual(self.snapshot()["current"]["active_site_count"], 3)

    def test_managed_campaign_path_phase_resolves_its_own_manifest(self):
        phase_start = (NOW - timedelta(minutes=2)).isoformat()
        with Store(self.path) as store:
            self._running_task(store, "https://current.example/")
            store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", ("anomaly_campaign:owned", dumps({
                "state": "paused", "groups": [{"batch_id": self.batch, "state": "paused"}]})))
            self._managed_job(store, state="running", phase="checking_paths", current_path_campaign_id="owned",
                              worker={"pid": 456, "process_start_ticks": 42, "phase": "checking_paths",
                                      "phase_started_at": phase_start, "updated_at": DATE})
        data = self.snapshot()
        self.assertEqual(data["effective_source"], "managed")
        self.assertEqual(data["worker"]["phase"], "checking_paths")
        self.assertEqual(data["worker"]["phase_started_at"], phase_start)
        self.assertEqual(data["current"]["kind"], "paths")
        self.assertEqual(data["current"]["batch_id"], self.batch)
        self.assertEqual(data["current"]["active_task_count"], 1)

    def test_malformed_parallel_setting_is_not_used_as_observed_activity(self):
        with Store(self.path) as store:
            self._parallel_limit(store, True)
            store.db.commit()
        current = self.snapshot()["current"]
        self.assertEqual(current["concurrency_limit"], 1)
        self.assertEqual(current["active_tasks"], [])

    def test_liveness_is_not_inferred_from_a_recent_checkpoint(self):
        with Store(self.path, readonly=True) as s:
            dead = monitor_snapshot(s, as_of=NOW, worker_probe=DEAD)
            unknown = monitor_snapshot(s, as_of=NOW, worker_probe=UNKNOWN)
        self.assertEqual(dead["state"], "interrupted")
        self.assertEqual(dead["plan"]["recorded_state"], "running")
        self.assertEqual(unknown["state"], "unknown")
        self.assertIsNone(unknown["worker"]["confirmed_running"])
        self.assertFalse(unknown["terminal"])

    def test_old_progress_can_be_stale_while_the_process_remains_alive(self):
        old = (NOW - timedelta(minutes=20)).isoformat()
        self.plan.update(updated_at=old, worker={"pid": 123, "process_start_ticks": 42,
                                                "phase": "analysis_cache", "updated_at": old})
        with Store(self.path) as s:
            self._save(s)
        result = self.snapshot()
        self.assertEqual(result["state"], "running")
        self.assertTrue(result["freshness"]["stale"])
        self.assertEqual(result["freshness"]["checkpoint_age_seconds"], 1200)

    def test_completion_needs_a_finish_date_and_is_distinct_from_errors(self):
        with Store(self.path) as s:
            self.plan["state"] = "complete"
            self._save(s)
        self.assertEqual(self.snapshot()["state"], "unknown")
        with Store(self.path) as s:
            self.plan["finished_at"] = DATE
            self._save(s)
        self.assertEqual(self.snapshot()["state"], "complete")
        self.assertEqual(self.brief()["recommendation"], "done")
        with Store(self.path) as s:
            self.plan.update(state="error", stop_reason="Fixture d’erreur de collecte")
            self._save(s)
        self.assertEqual(self.snapshot()["state"], "error")
        self.assertEqual(self.brief()["recommendation"], "inspect_stop")

    def test_no_campaign_or_missing_worker_stays_unknown(self):
        with Store(self.path) as s:
            self.plan.pop("worker")
            self._save(s)
        with Store(self.path, readonly=True) as s:
            result = monitor_snapshot(s, as_of=NOW)
        self.assertEqual(result["state"], "unknown")
        with Store(self.path) as s:
            s.db.execute("DELETE FROM metadata WHERE key LIKE 'research:%'")
            s.db.commit()
        self.assertFalse(self.snapshot()["available"])

    def test_managed_queue_on_empty_database_is_pending_without_an_active_worker_claim(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            job = self._managed_job(s)
        snapshot = self.snapshot()
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["state"], "pending")
        self.assertFalse(snapshot["terminal"])
        self.assertIsNone(snapshot["worker"]["confirmed_running"])
        self.assertEqual(snapshot["managed"]["queued"], 1)
        self.assertEqual(snapshot["managed"]["job_id"], job["id"])
        self.assertEqual(self.brief()["recommendation"], "wait")
        self.assertNotIn("PRIVATE_PAYLOAD", dumps(snapshot))

    def test_live_managed_campaign_overrides_completed_legacy_plan_without_erasing_history(self):
        with Store(self.path) as s:
            self.plan.update(state="complete", finished_at=DATE)
            self._save(s)
            job = self._managed_job(s, state="running", worker={"pid": 456, "process_start_ticks": 42})
        snapshot = self.snapshot()
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["effective_source"], "managed")
        self.assertEqual(snapshot["managed"]["job_id"], job["id"])
        self.assertEqual(snapshot["plan"]["recorded_state"], "complete")
        self.assertEqual(snapshot["plan"]["finished_at"], DATE)
        self.assertEqual(len(snapshot["waves"]), 1)
        self.assertFalse(snapshot["terminal"])
        self.assertIsNone(snapshot["finished_at"])

    def test_queued_work_after_a_completed_plan_never_reports_a_global_completion(self):
        with Store(self.path) as s:
            self.plan.update(state="complete", finished_at=DATE)
            self._save(s)
            self._managed_job(s)
        snapshot = self.snapshot()
        self.assertEqual(snapshot["state"], "pending")
        self.assertFalse(snapshot["terminal"])
        brief = self.brief()
        self.assertEqual(brief["recommendation"], "wait")
        self.assertEqual(brief["status"]["recorded_state"], "queued")

    def test_managed_export_process_has_its_own_exporting_state(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            self._managed_job(s, state="running", kind="export", worker={"pid": 456, "process_start_ticks": 42})
        snapshot = self.snapshot()
        self.assertEqual(snapshot["state"], "exporting")
        self.assertEqual(snapshot["worker"]["phase"], "exporting")
        self.assertEqual(snapshot["current"]["kind"], "export")
        self.assertFalse(snapshot["terminal"])

    def test_dead_managed_worker_is_interrupted_but_missing_birth_proof_stays_unknown(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            self._managed_job(s, state="running", worker={"pid": 456, "process_start_ticks": 42})
        with Store(self.path, readonly=True) as read:
            dead = monitor_snapshot(read, as_of=NOW, worker_probe=DEAD)
        self.assertEqual(dead["state"], "interrupted")
        with Store(self.path) as s:
            self._managed_job(s, state="running", worker={"pid": 456})
        self.assertEqual(self.snapshot()["state"], "unknown")
        self.assertIsNone(self.snapshot()["worker"]["confirmed_running"])

    def test_an_isolated_dead_or_errored_job_does_not_hide_an_active_legacy_collector(self):
        with Store(self.path) as s:
            self._managed_job(s, state="running", worker={"pid": 456, "process_start_ticks": 42})
            self._managed_job(s, 2, state="error")
        probe = lambda identity: {"confirmed_running": identity.get("pid") == 123, "pid": identity.get("pid"), "source": "fixture"} if identity else {}
        with Store(self.path, readonly=True) as read:
            snapshot = monitor_snapshot(read, as_of=NOW, worker_probe=probe)
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["effective_source"], "research")
        self.assertEqual(snapshot["worker"]["pid"], 123)
        self.assertEqual(snapshot["managed"]["error"], 1)

    def test_managed_research_retains_the_current_legacy_phase_and_batch(self):
        with Store(self.path) as s:
            self._managed_job(s, state="running", kind="research", worker={"pid": 123, "process_start_ticks": 42},
                              payload={"metadata_key": "research:fixture"})
        snapshot = self.snapshot()
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["worker"]["phase"], "checking_paths")
        self.assertEqual(snapshot["current"]["batch_id"], self.batch)

    def test_only_completed_dated_jobs_confirm_completion_and_queued_or_paused_jobs_prevent_it(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            self._managed_job(s, state="complete", finished_at=DATE)
        snapshot = self.snapshot()
        self.assertEqual(snapshot["state"], "complete")
        self.assertTrue(snapshot["terminal"])
        self.assertEqual(datetime.fromisoformat(snapshot["finished_at"]), NOW)
        self.assertEqual(self.brief()["recommendation"], "done")
        with Store(self.path) as s:
            self._managed_job(s, state="complete", finished_at=None)
        self.assertEqual(self.snapshot()["state"], "unknown")
        with Store(self.path) as s:
            self._managed_job(s, state="complete", finished_at=DATE)
            self._managed_job(s, 2, state="paused")
        self.assertEqual(self.snapshot()["state"], "paused")
        self.assertFalse(self.snapshot()["terminal"])

    def test_waiting_and_hard_limited_jobs_remain_distinct_from_success(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            tomorrow = (NOW + timedelta(days=1)).isoformat()
            self._managed_job(s, state="waiting", not_before=tomorrow)
        self.assertEqual(self.snapshot()["state"], "waiting")
        self.assertFalse(self.snapshot()["terminal"])
        self.assertEqual(self.snapshot()["managed"]["not_before"], tomorrow)
        with Store(self.path) as s:
            self._managed_job(s, state="limited", finished_at=DATE)
        self.assertEqual(self.snapshot()["state"], "stopped")
        self.assertEqual(self.brief()["recommendation"], "inspect_stop")

    def test_managed_inventory_is_preferred_only_when_its_counting_date_is_newer(self):
        old = (NOW - timedelta(minutes=2)).isoformat()
        self.plan["last_inventory_at"] = old
        with Store(self.path) as s:
            self._save(s)
            s.db.execute("INSERT INTO metadata VALUES ('managed_inventory',?)", (dumps({"generated_at": DATE,
                "summary": {"count": 7, "eligible_wordpress_sites": 30, "checked_wordpress_sites": 15, "unchecked_wordpress_sites": 15}}),))
            s.db.commit()
        snapshot = self.snapshot()
        self.assertEqual(snapshot["progress"]["analysis"]["wordpress_sites"], 30)
        self.assertEqual(snapshot["progress"]["analysis"]["counted_at"], DATE)
        self.plan["last_inventory_at"] = DATE
        with Store(self.path) as s:
            self._save(s)
            s.db.execute("UPDATE metadata SET value=? WHERE key='managed_inventory'", (dumps({"generated_at": old, "summary": {"count": 99}}),))
            s.db.commit()
        self.assertEqual(self.snapshot()["progress"]["analysis"]["anomaly_sites"], 4)

    def test_recent_and_historical_analysis_counts_are_separate(self):
        old = self.snapshot()["progress"]["analysis"]
        self.assertEqual(old["checked_sites"], 8)
        self.assertIsNone(old["checked_sites_total"])
        self.assertIsNone(old["stale_anomaly_sites"])
        self.assertIsNone(old["max_age_hours"])
        self.assertIsNone(old["corpus_sites_total"])
        self.plan["last_inventory_at"] = (NOW - timedelta(minutes=2)).isoformat()
        with Store(self.path) as s:
            self._save(s)
            s.db.execute("INSERT INTO metadata VALUES ('managed_inventory',?)", (dumps({
                "generated_at": DATE,
                "summary": {"count": 3, "corpus_sites_total": 100, "eligible_wordpress_sites": 30,
                            "checked_wordpress_sites": 8, "unchecked_wordpress_sites": 22,
                            "checked_wordpress_sites_total": 18, "checked_wordpress_sites_stale": 10,
                            "never_checked_wordpress_sites": 12, "stale_anomaly_sites": 4,
                            "max_age_hours": 48}}),))
            s.db.commit()
        current = self.snapshot()["progress"]["analysis"]
        self.assertEqual(current["corpus_sites_total"], 100)
        self.assertEqual((current["checked_sites_total"], current["checked_sites"],
                          current["stale_checked_sites"], current["never_checked_sites"]),
                         (18, 8, 10, 12))
        self.assertEqual((current["anomaly_sites"], current["stale_anomaly_sites"], current["max_age_hours"]),
                         (3, 4, 48))

    def test_managed_revision_changes_for_work_and_inventory_but_not_clock_only(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            self._managed_job(s)
        first = self.snapshot()
        with Store(self.path, readonly=True) as read:
            later = monitor_snapshot(read, as_of=NOW + timedelta(seconds=3), worker_probe=LIVE)
        self.assertEqual(first["revision"], later["revision"])
        with Store(self.path) as s:
            self._managed_job(s, state="running", worker={"pid": 456, "process_start_ticks": 42})
        self.assertNotEqual(first["revision"], self.snapshot()["revision"])
        before_inventory = self.snapshot()["revision"]
        with Store(self.path) as s:
            s.db.execute("INSERT INTO metadata VALUES ('managed_inventory',?)", (dumps({"generated_at": DATE, "summary": {"count": 3}}),))
            s.db.commit()
        self.assertNotEqual(before_inventory, self.snapshot()["revision"])

    def test_protocol_and_process_sampling_are_bounded_readonly_and_never_load_bodies(self):
        with Store(self.path) as s:
            self._remove_legacy(s)
            self._managed_job(s, state="running", worker={"pid": 456, "process_start_ticks": 42})
            for number in range(2, 155):
                self._managed_job(s, number, state="running", worker={"pid": number + 1000, "process_start_ticks": 42})
            s.db.execute("INSERT INTO metadata VALUES ('management_job:invalid','not-json')")
            self._managed_job(s, 999, version="untrusted-protocol", state="running", worker={"pid": 1, "process_start_ticks": 0})
            s.db.commit()
        seen, statements = [], []
        def probe(identity):
            seen.append(identity)
            return {"confirmed_running": False, "source": "fixture"}
        with Store(self.path, readonly=True) as read:
            read.db.set_trace_callback(statements.append)
            snapshot = monitor_snapshot(read, as_of=NOW, worker_probe=probe)
            self.assertEqual(read.db.total_changes, 0)
        self.assertEqual(snapshot["managed"]["total"], 154)
        self.assertLessEqual(len(seen), 6)  # Five managed identities plus the legacy probe.
        self.assertTrue(snapshot["managed"]["probe_truncated"])
        self.assertEqual(snapshot["state"], "unknown")
        self.assertTrue(any("LIMIT 5" in query for query in statements))
        self.assertTrue(any("LIMIT 100" in query for query in statements))
        self.assertFalse(any("page_json" in query for query in statements))

    def test_recent_findings_do_not_replace_the_historical_plan_key(self):
        with Store(self.path) as s:
            self._analysis(s, self._observation(s))
        self.assertEqual(self.snapshot()["plan"]["key"], "research:fixture")

    def test_semantic_revision_does_not_change_with_the_clock_until_stale(self):
        with Store(self.path, readonly=True) as s:
            one = monitor_snapshot(s, as_of=NOW, worker_probe=LIVE)
            later = monitor_snapshot(s, as_of=NOW + timedelta(seconds=3), worker_probe=LIVE)
            stale = monitor_snapshot(s, as_of=NOW + timedelta(minutes=5), worker_probe=LIVE)
        self.assertEqual(one["revision"], later["revision"])
        self.assertNotEqual(one["generated_at"], later["generated_at"])
        self.assertNotEqual(one["revision"], stale["revision"])

    def test_readonly_snapshot_sees_committed_work_while_writer_holds_transaction(self):
        with Store(self.path) as s:
            self._observation(s)
        before = self.snapshot()
        with Store(self.path) as writer:
            writer.db.execute("BEGIN IMMEDIATE")
            writer.db.execute("UPDATE metadata SET value=? WHERE key='research:fixture'", (dumps({**self.plan, "state": "error"}),))
            try:
                with Store(self.path, readonly=True) as reader:
                    statements = []
                    reader.db.set_trace_callback(statements.append)
                    result = monitor_snapshot(reader, as_of=NOW, worker_probe=LIVE)
                    brief = agent_brief(reader, as_of=NOW, worker_probe=LIVE)
                    self.assertEqual(reader.db.total_changes, 0)
                self.assertEqual(result["state"], before["state"])
                self.assertFalse(any("page_json" in x for x in statements))
                self.assertNotIn("RAW HTML", json.dumps([result, brief]))
                self.assertFalse(any(x.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "BEGIN IMMEDIATE")) for x in statements))
            finally:
                writer.db.rollback()

    def test_nested_read_snapshot_remains_owned_by_the_caller(self):
        with Store(self.path, readonly=True) as s:
            s.db.execute("BEGIN")
            monitor_snapshot(s, as_of=NOW, worker_probe=LIVE)
            self.assertTrue(s.db.in_transaction)

    def test_unchanged_cursor_packet_is_tiny_and_does_not_repeat_findings(self):
        with Store(self.path) as s:
            oid = self._observation(s)
            self._analysis(s, oid)
        first = self.brief()
        self.assertTrue(first["actionable"])
        second = self.brief(cursor=first["cursor"])
        self.assertFalse(second["changed"])
        self.assertFalse(second["actionable"])
        self.assertNotIn("events", second)
        self.assertLess(len(json.dumps(second).encode()), 500)

    def test_an_analysis_added_to_an_old_observation_is_not_lost(self):
        with Store(self.path) as s:
            oid = self._observation(s)
            self._analysis(s, oid, flag=False)
        first = self.brief()
        with Store(self.path) as s:
            self._analysis(s, oid, channel="f", code="new_warning")
        second = self.brief(cursor=first["cursor"])
        self.assertEqual(second["events"][0]["observation_id"], oid)
        self.assertEqual(second["events"][0]["codes"], ["new_warning"])

    def test_duplicate_channels_keep_refs_but_changed_evidence_still_notifies(self):
        with Store(self.path) as s:
            oid = self._observation(s)
            self._analysis(s, oid)
            self._analysis(s, oid, channel="f")
        first = self.brief()
        self.assertEqual(len(first["events"]), 1)
        self.assertEqual(set(first["events"][0]["channels"]), {"p", "f"})
        self.assertEqual(len(first["events"][0]["analysis_refs"]), 2)
        with Store(self.path) as s:
            self._analysis(s, oid, channel="s")
        duplicate = self.brief(cursor=first["cursor"])
        self.assertFalse(duplicate["actionable"])
        with Store(self.path) as s:
            self._analysis(s, oid, channel="f", code="second_warning", version="fixture-2")
        changed = self.brief(cursor=duplicate["cursor"])
        self.assertEqual(changed["events"][0]["codes"], ["second_warning"])

    def test_cursor_pagination_does_not_acknowledge_omitted_events(self):
        with Store(self.path) as s:
            ids = [self._observation(s, i) for i in range(12)]
            for i, oid in enumerate(ids):
                self._analysis(s, oid, channel=("p", "f", "s")[i % 3])
        result, collected = self.brief(limit=2), []
        for _ in range(10):
            collected.extend(e["observation_id"] for e in result.get("events", []))
            self.assertLessEqual(len(result.get("events", [])), 2)
            if not result.get("has_more"):
                break
            result = self.brief(cursor=result["cursor"], limit=2)
        self.assertEqual(set(collected), set(ids))
        self.assertEqual(len(collected), 12)

    def test_utf8_byte_bound_reduces_events_without_losing_following_rows(self):
        with Store(self.path) as s:
            ids = [self._observation(s, i) for i in range(8)]
            for oid in ids:
                self._analysis(s, oid, summary="🧪" * 1000, code="é" * 60)
        packet, seen = self.brief(limit=10), []
        for _ in range(10):
            self.assertLessEqual(len(json.dumps(packet, ensure_ascii=False).encode()), MAX_BRIEF_BYTES)
            seen.extend(x["observation_id"] for x in packet.get("events", []))
            if not packet.get("has_more"):
                break
            packet = self.brief(cursor=packet["cursor"], limit=10)
        self.assertEqual(set(seen), set(ids))

    def test_bootstrap_is_recent_and_not_a_whole_archive_replay(self):
        with Store(self.path) as s:
            for i in range(75):
                self._analysis(s, self._observation(s, i), flag=(i == 0))
        first = self.brief()
        self.assertFalse(first["actionable"])
        self.assertEqual(first["bootstrap_scope"], "latest_60_analyses_per_channel")

    def test_invalid_cursor_and_limit_fail_closed(self):
        packet = self.brief()
        bad_json = {"v": 1, "p": True, "f": 0, "s": 0, "r": "a" * 24}
        encoded = base64.urlsafe_b64encode(json.dumps(bad_json).encode()).decode().rstrip("=")
        for cursor in ("", "not a cursor", "a" * 300, encoded):
            with self.subTest(cursor=cursor[:30]), self.assertRaises(ValueError):
                self.brief(cursor=cursor)
        for limit in (0, 11, True, "5"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.brief(limit=limit)
        self.assertFalse(self.brief(cursor=packet["cursor"])["changed"])

    def test_explicit_detail_is_bounded_inert_and_has_only_retained_proofs(self):
        with Store(self.path) as s:
            oid = self._observation(s)
            self._analysis(s, oid, summary="<script>INERT</script>")
        with Store(self.path, readonly=True) as s:
            result = observation_detail(s, oid)
            self.assertEqual(s.db.total_changes, 0)
            self.assertEqual(result["sha256"], "a" * 64)
            self.assertFalse(result["raw_html_included"])
            self.assertNotIn("RAW HTML", json.dumps(result))
            self.assertEqual(result["analyses"][0]["findings"][0]["summary"], "<script>INERT</script>")
            with self.assertRaises(ValueError):
                observation_detail(s, oid + 12345)
            with self.assertRaises(ValueError):
                observation_detail(s, True)

    def test_real_process_birth_identity_without_signalling_or_locks(self):
        path = Path(f"/proc/{os.getpid()}/stat")
        if not path.exists():
            self.skipTest("Linux process birth identity unavailable")
        ticks = int(path.read_text().rsplit(") ", 1)[1].split()[19])
        self.assertTrue(process_worker_probe({"pid": os.getpid(), "process_start_ticks": ticks})["confirmed_running"])
        self.assertFalse(process_worker_probe({"pid": os.getpid(), "process_start_ticks": ticks + 1})["confirmed_running"])
        self.assertIsNone(process_worker_probe({})["confirmed_running"])

    def _queue_report(self, count=12, long=False):
        path = self.path.parent / "exports/repairs/repairs.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        sites = []
        for i in range(count):
            sites.append({"canonical_site_id": i + 1, "sites": [f"https://client-{i}.example"],
                          "roles": ["client"], "wordpress": [{"state": "current_detected", "proof": {
                              "observation_id": i + 1, "evidence": [{"value": "RAW ASSET NEVER RETURNED"}]}}],
                          "signals": [{"observation_id": i + 1, "url": f"https://client-{i}.example/devis/",
                                       "observed_at": (NOW + timedelta(seconds=i)).isoformat(),
                                       "findings": [{"code": "🧪" * 60 if long else "http_page_missing",
                                                     "summary": "🧪" * 1000 if long else "Page manquante"}]}],
                          "raw_body": "RAW HTML NEVER IN A QUEUE"})
        path.write_text(dumps({"generated_at": DATE, "sites": sites}))
        return path

    def test_explicit_saved_queue_is_paginated_and_not_a_whole_report_dump(self):
        self._queue_report()
        with Store(self.path, readonly=True) as s:
            first = review_queue(s, limit=3)
            self.assertTrue(first["available"])
            self.assertEqual(first["total"], 12)
            self.assertEqual(first["next_offset"], 3)
            self.assertEqual(first["cases"][0]["canonical_site_id"], 12)
            second = review_queue(s, limit=3, offset=first["next_offset"])
            self.assertNotEqual(first["cases"][0], second["cases"][0])
            self.assertNotIn("RAW HTML", json.dumps(first))
            self.assertNotIn("RAW ASSET", json.dumps(first))
            self.assertEqual(s.db.total_changes, 0)

    def test_saved_queue_missing_oversized_and_malformed_are_explicit(self):
        with Store(self.path, readonly=True) as s:
            self.assertFalse(review_queue(s)["available"])
            path = self._queue_report()
            path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
            too_big = review_queue(s)
            self.assertFalse(too_big["available"])
            self.assertEqual(too_big["unavailable_reason"], "report_size_or_type")
            path.write_text("not JSON")
            self.assertFalse(review_queue(s)["available"])
            path.write_text(dumps({"sites": [{"signals": None}]}))
            self.assertEqual(review_queue(s)["unavailable_reason"], "report_format")

    def test_saved_queue_refuses_file_and_directory_symlinks(self):
        path = self._queue_report()
        outside = self.path.parent / "other-report.json"
        path.rename(outside)
        path.symlink_to(outside)
        with Store(self.path, readonly=True) as s:
            self.assertFalse(review_queue(s)["available"])
        path.unlink()
        directory = path.parent
        directory.rmdir()
        replacement = self.path.parent / "replacement"
        replacement.mkdir()
        (replacement / "repairs.json").write_text(outside.read_text())
        directory.symlink_to(replacement, target_is_directory=True)
        with Store(self.path, readonly=True) as s:
            self.assertFalse(review_queue(s)["available"])

    def test_saved_queue_byte_cap_keeps_case_pagination_resumable(self):
        self._queue_report(count=12, long=True)
        seen, offset = [], 0
        with Store(self.path, readonly=True) as s:
            for _ in range(12):
                packet = review_queue(s, limit=10, offset=offset)
                self.assertLessEqual(len(json.dumps(packet, ensure_ascii=False).encode()), 8192)
                seen.extend(x["canonical_site_id"] for x in packet["cases"])
                if packet["next_offset"] is None:
                    break
                self.assertGreater(packet["next_offset"], offset)
                offset = packet["next_offset"]
        self.assertEqual(set(seen), set(range(1, 13)))

    def test_saved_queue_and_urls_have_explicit_bounds(self):
        self._queue_report()
        with Store(self.path, readonly=True) as s:
            for kwargs in ({"limit": 0}, {"limit": 11}, {"offset": -1}, {"offset": 100001}, {"offset": True}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    review_queue(s, **kwargs)
            self.assertEqual(review_queue(s, offset=100000)["cases"], [])
        with Store(self.path) as s:
            oid = self._observation(s)
            self._analysis(s, oid)
            s.db.execute("UPDATE tasks SET url=? WHERE id=(SELECT task_id FROM observations WHERE id=?)",
                         ("https://client.example/" + "x" * 1000, oid))
            s.db.commit()
        self.assertIsNone(self.brief()["events"][0]["url"])


if __name__ == "__main__":
    unittest.main()
