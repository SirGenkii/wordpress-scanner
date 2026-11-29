"""Local UI/API tests: persistence, read-only browsing and bounded actions."""
import csv
import http.client
import io
import json
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from wp_public_triage.dashboard import snapshot, sites_csv
from wp_public_triage.pipeline import configuration, run_batch
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.server import ReviewServer
from wp_public_triage.storage import Store
from wp_public_triage.storage import now
from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeCollector, fixtures


class FakeCLIProcess:
    """Popen-shaped completed process; never starts a collector."""
    def __init__(self, output=b"fixture progress\n", returncode=0):
        self.stdout = io.BytesIO(output)
        self.returncode = None
        self.result = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = self.result
        return self.returncode


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "corpus.sqlite3"
        with Store(self.path) as store:
            self.batch = store.create_batch(configuration(), source="import")
            store.add_discovery(self.batch, "import", "fixture", {"url": AGENCY_A})
            run_batch(store, self.batch, collector=FakeCollector(fixtures()), progress=lambda _: None)
            qualify_batch(store, self.batch)
            site = snapshot(store, self.batch)["sites"][0]
            self.site = site["site_id"]
            self.relation = site["relation_ids"][0]
            self.counts = self.metrics(store)
        self.server = ReviewServer(self.path, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host = f"127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.finish_jobs()
        self.thread.join(timeout=2)
        self.directory.cleanup()

    def metrics(self, store):
        return {table: store.one("SELECT COUNT(*) AS n FROM " + table)["n"]
                for table in ("sites", "claims", "observations", "http_calls", "api_calls", "technical_analyses")}

    def request(self, path, data=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        actual_headers = {"Host": self.host, **headers}
        if data is not None:
            actual_headers.setdefault("Content-Type", "application/json")
            actual_headers.setdefault("Origin", "http://" + self.host)
            actual_headers.setdefault("X-CSRF-Token", self.server.csrf_token)
        connection.request("GET" if data is None else "POST", path,
                           body=json.dumps(data) if data is not None else None, headers=actual_headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8-sig")
        content_type = response.getheader("Content-Type", "")
        result = json.loads(raw) if "application/json" in content_type else raw
        status, returned_headers = response.status, dict(response.getheaders())
        connection.close()
        return status, result, returned_headers

    def test_browse_detail_export_do_not_collect_or_decide(self):
        for path in ("/api/state", f"/api/site?batch={self.batch}&id={self.site}", f"/api/sites.csv?batch={self.batch}"):
            status, data, headers = self.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        with Store(self.path) as store:
            self.assertEqual(self.metrics(store), self.counts)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)

    def test_published_goal_report_is_local_readonly_and_has_no_script_permission(self):
        report = self.path.parent / 'exports' / 'anomalies' / 'index.html'
        report.parent.mkdir(parents=True)
        report.write_text('<!doctype html><title>Objectif 50</title><p>9 dossiers datés</p>')
        with patch.object(Store, 'purge_raw', side_effect=AssertionError('Report must not mutate SQLite')):
            status, body, headers = self.request('/reports/anomalies')
        self.assertEqual(status, 200)
        self.assertIn('9 dossiers datés', body)
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertNotIn("script-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(headers['Cache-Control'], 'no-store')
        with Store(self.path) as store:
            self.assertEqual(self.metrics(store), self.counts)

    def test_goal_report_missing_or_symlink_does_not_expose_another_file(self):
        self.assertEqual(self.request('/reports/anomalies')[0], 404)
        report = self.path.parent / 'exports' / 'anomalies' / 'index.html'
        report.parent.mkdir(parents=True)
        report.symlink_to(self.path)
        self.assertEqual(self.request('/reports/anomalies')[0], 404)
        self.assertEqual(self.request('/reports/anomalies', Host='foreign.example')[0], 403)

    def test_repair_report_uses_its_own_static_readonly_destination(self):
        self.assertEqual(self.request('/reports/repairs')[0], 404)
        report = self.path.parent / 'exports' / 'repairs' / 'index.html'
        report.parent.mkdir(parents=True)
        report.write_text('<!doctype html><title>Vérifications prioritaires</title><p>Contact en erreur</p>')
        with patch.object(Store, 'purge_raw', side_effect=AssertionError('Read-only report')):
            status, body, headers = self.request('/reports/repairs')
        self.assertEqual(status, 200)
        self.assertIn('Contact en erreur', body)
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertNotIn("script-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(headers['Cache-Control'], 'no-store')
        report.unlink()
        report.symlink_to(self.path)
        self.assertEqual(self.request('/reports/repairs')[0], 404)
        self.assertEqual(self.request('/reports/repairs', Host='foreign.example')[0], 403)

    def test_revision_detects_cli_analysis_or_owner_edits_without_a_full_refresh(self):
        status, marker, _ = self.request("/api/revision")
        self.assertEqual(status, 200)
        self.assertEqual(marker["revision"], self.request("/api/state")[1]["revision"])
        with Store(self.path) as store:
            from wp_public_triage.front import analyze_front_batch
            analyze_front_batch(store)
        changed = self.request("/api/revision")[1]["revision"]
        self.assertNotEqual(marker["revision"], changed)
        self.assertEqual(changed, self.request("/api/state")[1]["revision"])
        self.request("/api/notes", {"site_id": self.site, "body": "Modification de fixture à voir dans le tableau"})
        self.assertNotEqual(changed, self.request("/api/revision")[1]["revision"])

    def test_http_reads_keep_committed_snapshot_while_another_writer_holds_its_transaction(self):
        paths = ("/api/revision", f"/api/state?batch={self.batch}",
                 f"/api/site?batch={self.batch}&id={self.site}", f"/api/sites.csv?batch={self.batch}")
        committed = {path: self.request(path)[1] for path in paths}
        connect = sqlite3.connect
        sql, connections = [], []

        def traced_connect(*args, **kwargs):
            connections.append((args, dict(kwargs)))
            # A mistaken write fails immediately rather than waiting ten seconds
            # for the writer deliberately held by this test.
            kwargs["timeout"] = 0
            db = connect(*args, **kwargs)
            db.set_trace_callback(sql.append)
            return db

        with Store(self.path) as writer:
            writer.db.execute("BEGIN IMMEDIATE")
            writer.db.execute("INSERT INTO site_notes(site_id,body,actor,created_at) VALUES (?,?,?,?)",
                              (self.site, "Note non commitée", "fixture", now()))
            try:
                with patch("wp_public_triage.storage.sqlite3.connect", side_effect=traced_connect), \
                        patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not purge")), \
                        patch.object(self.server, "start_refresh") as start:
                    for path in paths:
                        with self.subTest(path=path):
                            status, data, _ = self.request(path)
                            self.assertEqual(status, 200)
                            self.assertEqual(data, committed[path])
                    start.assert_not_called()
                self.assertEqual(len(connections), len(paths))
                self.assertTrue(all(args[0].endswith("?mode=ro") and kwargs["uri"]
                                    for args, kwargs in connections))
                self.assertTrue(any(statement == "PRAGMA query_only=ON" for statement in sql))
                self.assertFalse(any(statement.lstrip().upper().startswith(
                    ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP", "PRAGMA JOURNAL_MODE", "BEGIN IMMEDIATE"))
                    for statement in sql))
                writer.db.commit()
            finally:
                writer.db.rollback()
        self.assertNotEqual(self.request("/api/revision")[1], committed["/api/revision"])
        detail = self.request(f"/api/site?batch={self.batch}&id={self.site}")[1]
        self.assertEqual(detail["notes"][0]["body"], "Note non commitée")
        with Store(self.path, readonly=True) as store:
            self.assertEqual(self.metrics(store), self.counts)

    def test_readonly_store_preserves_expired_raw_and_rejects_writes(self):
        with Store(self.path) as writer:
            with writer.transaction():
                writer.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00'")
            before = writer.rows("SELECT id,page_json FROM observations ORDER BY id")
        self.assertTrue(any("text" in json.loads(row["page_json"]) for row in before))
        with patch.object(Store, "purge_raw", side_effect=AssertionError("read must not purge")):
            with Store(self.path, readonly=True) as store:
                self.assertEqual(store.db.execute("PRAGMA query_only").fetchone()[0], 1)
                self.assertEqual(store.rows("SELECT id,page_json FROM observations ORDER BY id"), before)
                self.assertEqual(store.db.total_changes, 0)
                with self.assertRaises(sqlite3.OperationalError):
                    store.db.execute("UPDATE metadata SET value='invalid' WHERE key='schema_version'")
                self.assertEqual(store.db.total_changes, 0)

    def test_lists_notes_reviews_persist_without_mutating_evidence(self):
        status, result, _ = self.request("/api/lists", {"name": "=Liste à revoir"})
        self.assertEqual(status, 200)
        list_id = result["result"]["id"]
        self.assertEqual(self.request("/api/membership", {"site_id": self.site, "list_id": list_id, "action": "add"})[0], 200)
        note = '<img src=x onerror="alert(1)"> Donnée inerte'
        self.assertEqual(self.request("/api/notes", {"site_id": self.site, "body": note})[0], 200)
        self.assertEqual(self.request("/api/reviews", {"relation_id": self.relation, "decision": "rejected", "reason": "Relation écartée dans la fixture"})[0], 200)
        status, detail, _ = self.request(f"/api/site?batch={self.batch}&id={self.site}")
        self.assertEqual(detail["notes"][0]["body"], note)
        self.assertEqual(detail["relations"][0]["review"]["decision"], "rejected")
        csv_result = self.request(f"/api/sites.csv?batch={self.batch}")[1]
        row = next(csv.DictReader(io.StringIO(csv_result)))
        self.assertEqual(row["listes"], "'=Liste à revoir")
        self.assertEqual(row["decision_humaine"], "rejected")
        with Store(self.path) as store:
            self.assertEqual(self.metrics(store), self.counts)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM site_notes")["n"], 1)

    def test_foreign_origin_host_and_missing_token_cannot_mutate(self):
        for headers in ({"Origin": "https://foreign.example"}, {"X-CSRF-Token": ""}, {"X-CSRF-Token": "é"}, {"Host": "foreign.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("/api/lists", {"name": "Interdit"}, **headers)[0], 403)
        self.assertEqual(self.request("/api/state", Host="foreign.example")[0], 403)
        self.assertEqual(self.request("/.env.local")[0], 404)
        with Store(self.path) as store:
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM site_lists")["n"], 0)

    def test_invalid_data_does_not_create_notes_reviews_or_memberships(self):
        actions = [("/api/notes", {"site_id": self.site, "body": " "}),
                   ("/api/notes", {"site_id": True, "body": "Texte"}),
                   ("/api/reviews", {"relation_id": self.relation, "decision": "accepted", "reason": ""}),
                   ("/api/reviews", {"relation_id": self.relation, "decision": "invalid", "reason": "Texte"}),
                   ("/api/reviews", {"relation_id": 2 ** 100, "decision": "accepted", "reason": "Texte"}),
                   ("/api/membership", {"site_id": self.site, "list_id": 999, "action": "add"}),
                   ("/api/refresh", {"batch_id": self.batch, "site_ids": []})]
        for path, body in actions:
            with self.subTest(path=path,body=body):
                self.assertEqual(self.request(path, body)[0], 400)
        with Store(self.path) as store:
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM site_notes")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)

    def test_new_refresh_is_an_explicit_post_and_not_a_read(self):
        with patch.object(self.server, "start_refresh", return_value="fixture-refresh") as start:
            self.request("/api/state")
            start.assert_not_called()
            status, data, _ = self.request("/api/refresh", {"batch_id": self.batch, "site_ids": [self.site]})
            self.assertEqual(status, 202)
            self.assertEqual(data["batch_id"], "fixture-refresh")
            start.assert_called_once_with(self.batch, [self.site])

    def test_global_front_reads_are_inert_and_inspect_requires_explicit_post(self):
        with patch.object(self.server, "start_refresh", return_value="fixture-front") as start:
            status, data, _ = self.request("/api/state")
            self.assertEqual(status, 200)
            self.assertEqual(data["batch"]["id"], "all")
            self.assertEqual(len(data["sites"]), 1)
            self.assertEqual(data["sites"][0]["front"]["triage"]["state"], "not_analyzed")
            self.assertEqual(self.request(f"/api/site?batch=all&id={self.site}")[0], 200)
            self.assertEqual(self.request("/api/sites.csv?batch=all")[0], 200)
            start.assert_not_called()
            status, _, _ = self.request("/api/inspect", {"batch_id": "all", "site_ids": [self.site]})
            self.assertEqual(status, 202)
            start.assert_called_once_with("all", [self.site], inspect=True)
        with Store(self.path) as store:
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM front_analyses")["n"], 0)
            self.assertEqual(self.metrics(store), self.counts)

    def test_browser_render_requires_explicit_post_and_session_token(self):
        with patch.object(self.server, "start_refresh", return_value="fixture-browser") as start:
            self.request("/api/state")
            self.request(f"/api/site?batch=all&id={self.site}")
            start.assert_not_called()
            body = {"batch_id": "all", "site_ids": [self.site]}
            self.assertEqual(self.request("/api/render", body, **{"X-CSRF-Token": ""})[0], 403)
            start.assert_not_called()
            status, data, _ = self.request("/api/render", body)
            self.assertEqual(status, 202)
            self.assertEqual(data["batch_id"], "fixture-browser")
            start.assert_called_once_with("all", [self.site], render=True)
        with Store(self.path) as store:
            self.assertEqual(self.metrics(store), self.counts)

    def test_http_jobs_exec_same_cli_resume_after_releasing_creation_lock(self):
        from wp_public_triage.cli import runner_lock
        from wp_public_triage.server import ROOT
        calls = []

        def factory(command, **kwargs):
            # The CLI must be able to reacquire the existing runner lock and
            # SQLite writer lock. It cannot inherit the creation transaction.
            with runner_lock(self.path), sqlite3.connect(self.path, timeout=0) as db:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            with Store(self.path, readonly=True) as store:
                batch = store.batch(command[-1])
            calls.append((command, kwargs, batch))
            return FakeCLIProcess()

        self.server.process_factory = factory
        with patch("wp_public_triage.refresh.run_refresh", side_effect=AssertionError("no in-thread collector")), \
                patch("wp_public_triage.front.run_front_check", side_effect=AssertionError("no in-thread collector")), \
                patch("wp_public_triage.browsing.run_browser_check", side_effect=AssertionError("no in-thread collector")):
            for endpoint, source in (("refresh", "refresh"), ("inspect", "front_check"), ("render", "browser")):
                with self.subTest(source=source):
                    status, data, _ = self.request("/api/" + endpoint, {"batch_id": "all", "site_ids": [self.site]})
                    self.assertEqual(status, 202)
                    self.server.job_thread.join(timeout=3)
                    self.assertFalse(self.server.busy)
                    self.assertIsNone(self.server.job["error"])
                    command, kwargs, batch = calls[-1]
                    self.assertEqual(command, [sys.executable, "-m", "wp_public_triage", "--db", str(self.path.resolve()), "resume", data["batch_id"]])
                    self.assertEqual(batch["source"], source)
                    self.assertEqual(batch["config"]["refresh_selections"][0]["site_id"], self.site)
                    self.assertEqual([batch["config"][key] for key in ("max_sites", "max_gets", "max_seconds")],
                                     [5, 300, 600] if source == "browser" else [10, 60, 180])
                    self.assertEqual(kwargs["cwd"], ROOT)
                    self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
                    self.assertEqual(kwargs["stdout"], subprocess.PIPE)
                    self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
                    self.assertTrue(kwargs["start_new_session"])
                    self.assertEqual(kwargs["env"]["PYTHONUNBUFFERED"], "1")
                    self.assertNotIn("shell", kwargs)
                    self.assertNotIn("preexec_fn", kwargs)
        self.assertEqual(len(calls), 3)
        with Store(self.path, readonly=True) as store:
            self.assertEqual(self.metrics(store), self.counts)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM batches")["n"], 4)

    def test_resume_rejects_discovery_source_before_starting_a_child(self):
        self.server.process_factory = Mock()
        status, result, _ = self.request("/api/refresh/resume", {"batch_id": self.batch})
        self.assertEqual(status, 400)
        self.server.process_factory.assert_not_called()
        self.assertFalse(self.server.busy)
        with Store(self.path, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM batches")["n"], 1)
            self.assertEqual(self.metrics(store), self.counts)

    def test_cli_logs_are_bounded_and_only_owned_logs_are_retained(self):
        from wp_public_triage.server import MAX_JOB_LOG_BYTES, MAX_JOB_LOGS
        directory = self.path.parent / "jobs"
        directory.mkdir()
        untouched = directory / "owner-notes.log"
        untouched.write_bytes(b"keep")
        for index in range(MAX_JOB_LOGS + 4):
            (directory / ("job-" + format(index, "024x") + ".log")).write_bytes(b"old")
        self.server.process_factory = lambda *a, **kw: FakeCLIProcess(b"x" * (MAX_JOB_LOG_BYTES * 3))
        batch = self.server.start_refresh(self.batch, [self.site])
        self.server.job_thread.join(timeout=3)
        self.assertFalse(self.server.busy)
        self.assertIsNone(self.server.job["error"])
        logs = list(directory.glob("job-*.log"))
        self.assertEqual(len(logs), MAX_JOB_LOGS)
        self.assertEqual(max(path.stat().st_size for path in logs), MAX_JOB_LOG_BYTES)
        self.assertEqual(untouched.read_bytes(), b"keep")
        self.assertEqual(self.server.job["batch_id"], batch)

    def test_spawn_failure_remains_resumable_in_the_same_batch_without_new_quota(self):
        self.server.process_factory = Mock(side_effect=OSError("fixture exec unavailable"))
        batch = self.server.start_refresh(self.batch, [self.site])
        self.server.job_thread.join(timeout=3)
        self.assertFalse(self.server.busy)
        self.assertIn("fixture exec unavailable", self.server.job["error"])
        with Store(self.path, readonly=True) as store:
            before = store.batch(batch)
            tasks = store.rows("SELECT id,state,attempts FROM tasks WHERE batch_id=?", (batch,))
            self.assertEqual({task["state"] for task in tasks}, {"pending"})
            count = store.one("SELECT COUNT(*) AS n FROM batches")["n"]
        self.server.process_factory = Mock(return_value=FakeCLIProcess(returncode=2))
        status, result, _ = self.request("/api/refresh/resume", {"batch_id": batch})
        self.assertEqual((status, result["batch_id"]), (202, batch))
        self.server.job_thread.join(timeout=3)
        with Store(self.path, readonly=True) as store:
            self.assertEqual(store.batch(batch), before)
            self.assertEqual(store.rows("SELECT id,state,attempts FROM tasks WHERE batch_id=?", (batch,)), tasks)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM batches")["n"], count)
            self.assertEqual(self.metrics(store), self.counts)
        self.assertEqual(self.server.process_factory.call_args.args[0][-2:], ["resume", batch])

    def test_real_cli_resume_of_completed_synthetic_batch_is_idempotent_and_offline(self):
        from wp_public_triage.refresh import create_refresh
        with Store(self.path) as store:
            batch = create_refresh(store, self.batch, [self.site])
            with store.transaction():
                store.db.execute("UPDATE tasks SET state='done' WHERE batch_id=?", (batch,))
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch,))
            config = store.batch(batch)["config"]
            tasks = store.rows("SELECT id,state,attempts FROM tasks WHERE batch_id=?", (batch,))
            total_batches = store.one("SELECT COUNT(*) AS n FROM batches")["n"]
        self.assertEqual(self.server.start_refresh(batch), batch)
        self.server.job_thread.join(timeout=5)
        self.assertFalse(self.server.busy)
        self.assertIsNone(self.server.job["error"])
        self.assertEqual(self.server.job["returncode"], 0)
        self.assertEqual(self.server.job["state"], "complete")
        with Store(self.path, readonly=True) as store:
            self.assertEqual(store.batch(batch)["config"], config)
            self.assertEqual(store.rows("SELECT id,state,attempts FROM tasks WHERE batch_id=?", (batch,)), tasks)
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM batches")["n"], total_batches)
            self.assertEqual(self.metrics(store), self.counts)

    def test_shutdown_interrupts_only_owned_cli_and_preserves_pending_work(self):
        processes, created = [], threading.Event()

        def factory(command, **kwargs):
            process = subprocess.Popen([sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(20)"], **kwargs)
            processes.append(process)
            created.set()
            return process

        sentinel = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        try:
            self.server.process_factory = factory
            batch = self.server.start_refresh(self.batch, [self.site])
            self.assertTrue(created.wait(timeout=2))
            with self.assertRaisesRegex(ValueError, "déjà en cours"):
                self.server.start_refresh(batch)
            self.server.finish_jobs()
            self.assertFalse(self.server.busy)
            self.assertIsNotNone(processes[0].poll())
            self.assertIsNone(sentinel.poll())
            self.assertIsNone(self.server.job_process)
            self.assertIn("reprendre le même lot", self.server.job["message"])
            with Store(self.path, readonly=True) as store:
                self.assertEqual(store.one("SELECT state FROM tasks WHERE batch_id=?", (batch,))["state"], "pending")
                self.assertEqual(self.metrics(store), self.counts)
        finally:
            sentinel.terminate()
            sentinel.wait(timeout=3)

    def test_forced_stop_is_bounded_to_the_created_session(self):
        process = Mock(pid=654321)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("fixture", 8), subprocess.TimeoutExpired("fixture", 2), 0]
        with patch("wp_public_triage.server.os.getpgid", return_value=process.pid), \
                patch("wp_public_triage.server.os.getpgrp", return_value=123), \
                patch("wp_public_triage.server.os.killpg") as killpg:
            self.server._stop_job_process(process)
        process.send_signal.assert_called_once_with(signal.SIGINT)
        self.assertEqual(killpg.call_args_list[0].args, (process.pid, signal.SIGTERM))
        self.assertEqual(killpg.call_args_list[1].args, (process.pid, signal.SIGKILL))
        self.assertEqual([call.kwargs["timeout"] for call in process.wait.call_args_list], [8, 2, 2])

    def test_global_selection_uses_explicit_corpus_scope_and_does_not_admit_arbitrary_sites(self):
        from wp_public_triage.dashboard import collection_parent
        with Store(self.path) as store:
            self.assertEqual(collection_parent(store, "all", [self.site]), "all")
            for ids in ([], [True], [999999], [self.site] * 11):
                with self.subTest(ids=ids), self.assertRaises(ValueError):
                    collection_parent(store, "all", ids)

    def test_global_selection_accepts_sites_without_a_common_source_batch(self):
        from wp_public_triage.dashboard import collection_parent
        from wp_public_triage.refresh import create_refresh
        from wp_public_triage.tests.test_refresh import additional_parent
        with Store(self.path) as store:
            other, other_site = additional_parent(store)
            before = store.db.total_changes
            parent = collection_parent(store, "all", [self.site, other_site])
            self.assertEqual(parent, "all")
            self.assertEqual(collection_parent(store, None, [self.site, other_site]), "all")
            self.assertEqual(store.db.total_changes, before)
            batch = create_refresh(store, parent, [self.site, other_site])
            self.assertEqual(store.batch(batch)["config"]["provenance_batch_ids"], sorted([self.batch, other]))

    def test_source_views_include_only_their_sites_from_a_global_refresh(self):
        from wp_public_triage.refresh import create_refresh, run_refresh
        from wp_public_triage.tests.test_refresh import additional_parent
        from wp_public_triage.tests.test_pipeline import html_page
        with Store(self.path) as store:
            other, other_site = additional_parent(store)
            batch = create_refresh(store, "all", [self.site, other_site])
            selected = store.batch(batch)["config"]["refresh_selections"]
            pages = {item["url"]: html_page(item["url"], '<title>Actualisation globale</title><h1>Client actuel</h1>', fetched_at=now()) for item in selected}
            run_refresh(store, batch, collector=FakeCollector(pages), progress=lambda _: None)
            before = store.db.total_changes
            for parent, expected in ((self.batch, self.site), (other, other_site)):
                state = snapshot(store, parent)
                self.assertEqual([site["site_id"] for site in state["sites"]], [expected])
                refreshed = next(row for row in state["refreshes"] if row["id"] == batch)
                self.assertEqual(refreshed["site_count"], 1)
                self.assertEqual(refreshed["global_site_count"], 2)
                observation = state["sites"][0]
                self.assertEqual(observation["observation_source_batch_id"], batch)
                actual = [row for row in observation["technical_observations"] if row["source_batch_id"] == batch]
                self.assertEqual(len(actual), 1)
                self.assertEqual(actual[0]["site"], observation["site"])
            self.assertEqual(store.db.total_changes, before)

    def test_global_export_keeps_proof_and_separates_wordpress_certainty(self):
        from wp_public_triage.exporting import export_corpus
        from wp_public_triage.front import analyze_front_batch
        with Store(self.path) as store:
            analyze_front_batch(store)
            store.review(self.relation, "rejected", "Fixture conservée")
            before = self.metrics(store)
            out = Path(self.directory.name) / "exports"
            summary = export_corpus(store, out)
            self.assertEqual(summary["network_calls"], 0)
            self.assertEqual(self.metrics(store), before)
            document = json.loads((out / "corpus.json").read_text())
            self.assertEqual(document["details"][0]["relations"][0]["review"]["decision"], "rejected")
            self.assertTrue(document["sites"][0]["sources"])
            self.assertNotEqual(document["sites"][0]["front"]["triage"]["state"], "not_analyzed")
            for row in csv.DictReader(io.StringIO((out / "wordpress.csv").read_text(encoding="utf-8-sig"))):
                self.assertEqual((row["cms"], row["cms_etat"]), ("WordPress", "detected"))

    def test_empty_database_is_readable(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "empty.sqlite3") as store:
            data = snapshot(store)
            self.assertEqual(data["sites"], [])
            self.assertIsNone(data["batch"])
            self.assertEqual(data["lists"], [])

    def test_refresh_overlays_new_observation_without_rewriting_parent_report(self):
        from wp_public_triage.exporting import batch_report
        from wp_public_triage.refresh import create_refresh, run_refresh
        from wp_public_triage.tests.test_pipeline import html_page
        with Store(self.path) as store:
            parent = batch_report(store, self.batch)
            original = parent["sites"][0]["observed_at"]
            refresh = create_refresh(store, self.batch, [self.site])
            task = store.one("SELECT * FROM tasks WHERE batch_id=?", (refresh,))
            pages = {task["url"]: html_page(task["url"], '<meta name="generator" content="WordPress 6.8"><h1>Client actuel</h1>', fetched_at=now())}
            run_refresh(store, refresh, collector=FakeCollector(pages), progress=lambda _: None)
            state = snapshot(store, self.batch)
            current = state["sites"][0]
            self.assertEqual(current["cms"]["name"], "WordPress")
            self.assertEqual(current["observation_source_batch_id"], refresh)
            self.assertEqual(len(current["technical_observations"]), 3)
            historical = batch_report(store, self.batch)["sites"][0]
            self.assertEqual(historical["observed_at"], original)
            self.assertNotEqual(historical["cms"].get("name"), "WordPress")
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)
            row = next(csv.DictReader(io.StringIO(sites_csv(state).lstrip('\ufeff'))))
            self.assertEqual(row["lot_reference"], self.batch)
            self.assertEqual(row["lot_observation"], refresh)
            self.assertEqual(int(row["observation_id"]), current["observation_id"])


class ReadonlyStoreTests(unittest.TestCase):
    def test_missing_path_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing-parent" / "corpus.sqlite3"
            with self.assertRaises(sqlite3.OperationalError):
                Store(path, readonly=True)
            self.assertFalse(path.parent.exists())

    def test_version_validation_is_read_only_and_uri_preserves_special_path_characters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "corpus # question?.sqlite3"
            with Store(path):
                pass
            with Store(path, readonly=True) as store:
                self.assertEqual(store.one("SELECT value FROM metadata WHERE key='schema_version'")["value"], "1")
            for value in ("2", None):
                with sqlite3.connect(path) as db:
                    db.execute("DELETE FROM metadata WHERE key='schema_version'")
                    if value is not None:
                        db.execute("INSERT INTO metadata(key,value) VALUES ('schema_version',?)", (value,))
                with self.subTest(version=value), self.assertRaisesRegex(ValueError, "Version de base"):
                    Store(path, readonly=True)
                with sqlite3.connect(path) as db:
                    row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                    self.assertEqual(row, (value,) if value is not None else None)


if __name__ == "__main__":
    unittest.main()
