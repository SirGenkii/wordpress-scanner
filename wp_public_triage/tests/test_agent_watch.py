"""Agent waits are bounded, cheap and independent from collection or reviews."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wp_public_triage.agent_watch import (
    _binding, load_cursor, main, save_cursor, wait_for_update,
)
from wp_public_triage.storage import Store


def brief(cursor="c1", *, state="running", actionable=False, **extra):
    return {"version": "fixture", "changed": True, "cursor": cursor,
            "state": state, "terminal": False, "actionable": actionable,
            "recommendation": "analyze" if actionable else "wait", **extra}


class Clock:
    def __init__(self):
        self.now = 0
        self.sleeps = []

    def read(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class AgentWaitTests(unittest.TestCase):
    def test_counter_changes_wait_without_emitting_until_new_signals(self):
        packets = iter([brief("c1", status={"pages": 1}), brief("c2", status={"pages": 2}),
                        brief("c3", actionable=True, events=[{"observation_id": 9}])])
        cursors = []

        def read(cursor):
            cursors.append(cursor)
            return next(packets)

        clock = Clock()
        result = wait_for_update(read, cursor="before", timeout=60, interval=5,
                                 clock=clock.read, sleep=clock.sleep)
        self.assertEqual(cursors, ["before", "c1", "c2"])
        self.assertEqual(clock.sleeps, [5, 5])
        self.assertEqual(result["watch_reason"], "new_signals")
        self.assertEqual(result["cursor"], "c3")

    def test_unchanged_tiny_packet_does_not_look_like_worker_disappearance(self):
        packets = iter([brief(worker={"confirmed_running": True}),
                        brief("c1", changed=False),
                        brief("c2", state="waiting")])
        clock = Clock()
        result = wait_for_update(lambda _: next(packets), timeout=60, interval=5,
                                 clock=clock.read, sleep=clock.sleep)
        self.assertEqual(result["watch_reason"], "status_changed")
        self.assertEqual(result["state"], "waiting")
        self.assertEqual(len(clock.sleeps), 2)

    def test_terminal_or_unconfirmed_worker_returns_without_waiting(self):
        for packet in (brief(state="complete", terminal=True, recommendation="done"),
                       brief(state="interrupted", recommendation="inspect_stop"),
                       brief(state="unknown", recommendation="inspect_stop")):
            with self.subTest(state=packet["state"]):
                clock = Clock()
                result = wait_for_update(lambda _: packet, clock=clock.read, sleep=clock.sleep)
                self.assertEqual(result["watch_reason"], "collector_state")
                self.assertEqual(clock.sleeps, [])

    def test_timeout_is_not_collector_completion_and_never_exceeds_deadline(self):
        clock = Clock()
        result = wait_for_update(lambda _: brief(), timeout=12, interval=5,
                                 clock=clock.read, sleep=clock.sleep)
        self.assertEqual(clock.sleeps, [5, 5, 2])
        self.assertEqual(clock.now, 12)
        self.assertTrue(result["wait_timed_out"])
        self.assertEqual(result["watch_reason"], "timeout")
        self.assertEqual(result["state"], "running")
        self.assertFalse(result["terminal"])

    def test_wait_guards_and_bad_packets_fail_closed(self):
        for options in ({"timeout": 0}, {"timeout": 3601}, {"interval": 4}, {"interval": 61}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                wait_for_update(lambda _: brief(), **options)
        for packet in ({}, {"cursor": 5, "state": "running"}, {"cursor": "c"}):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                wait_for_update(lambda _: packet)


class AgentCLITests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.db = self.root / "triage.sqlite3"
        with Store(self.db):
            pass
        self.binding = _binding(self.db)
        self.cursor = self.root / "agent" / "cursor.json"
        self.out, self.err = io.StringIO(), io.StringIO()

    def tearDown(self):
        self.directory.cleanup()

    def run_cli(self, backend, *options):
        with patch.dict(sys.modules, {"wp_public_triage.monitoring": backend}), \
                patch.object(Store, "purge_raw", side_effect=AssertionError("Reader must not purge")):
            return main(["--db", str(self.db), *options], stdout=self.out, stderr=self.err)

    def test_once_defaults_to_small_readonly_brief_and_reuses_own_cursor(self):
        seen = []

        def read(store, *, cursor, limit):
            self.assertTrue(store.readonly)
            self.assertEqual(store.db.execute("PRAGMA query_only").fetchone()[0], 1)
            seen.append((cursor, limit))
            return brief("seen-1", changed=cursor != "seen-1")

        backend = SimpleNamespace(agent_brief=read, observation_detail=lambda *_: None)
        self.assertEqual(self.run_cli(backend, "--cursor-file", str(self.cursor)), 0)
        self.assertEqual(load_cursor(self.cursor, self.binding), "seen-1")
        self.assertEqual(self.run_cli(backend, "--cursor-file", str(self.cursor), "--once"), 0)
        self.assertEqual(seen, [(None, 5), ("seen-1", 5)])
        packets = [json.loads(line) for line in self.out.getvalue().splitlines()]
        self.assertEqual(len(packets), 2)
        self.assertFalse(packets[1]["changed"])
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM site_notes")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)

    def test_details_does_not_advance_or_read_cursor_file(self):
        save_cursor(self.cursor, self.binding, "before")
        backend = SimpleNamespace(agent_brief=lambda *_: self.fail("Brief not requested"),
                                  observation_detail=lambda store, oid: {"observation_id": oid, "findings": []})
        self.assertEqual(self.run_cli(backend, "--details", "12", "--cursor-file", str(self.cursor)), 0)
        self.assertEqual(json.loads(self.out.getvalue())["observation_id"], 12)
        self.assertEqual(load_cursor(self.cursor, self.binding), "before")

    def test_queue_passes_pagination_and_never_reads_or_advances_a_cursor(self):
        save_cursor(self.cursor, self.binding, "before")
        seen = []

        def queue(store, *, limit, offset):
            self.assertTrue(store.readonly)
            seen.append((limit, offset))
            return {"available": True, "total": 9, "offset": offset, "next_offset": 8,
                    "cases": [{"canonical_site_id": 22, "signals": [{"observation_id": 17}]}]}

        backend = SimpleNamespace(review_queue=queue,
                                  agent_brief=lambda *_: self.fail("Brief not requested"),
                                  observation_detail=lambda *_: self.fail("Detail not requested"))
        with patch("wp_public_triage.agent_watch.load_cursor", side_effect=AssertionError("No cursor read")), \
                patch("wp_public_triage.agent_watch.save_cursor", side_effect=AssertionError("No cursor write")):
            self.assertEqual(self.run_cli(backend, "--queue", "--offset", "5", "--limit", "3",
                                          "--cursor-file", str(self.cursor)), 0)
        packet = json.loads(self.out.getvalue())
        self.assertEqual(packet["cases"][0]["signals"][0]["observation_id"], 17)
        self.assertEqual(seen, [(3, 5)])
        self.assertEqual(load_cursor(self.cursor, self.binding), "before")
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM site_notes")["n"], 0)

    def test_queue_rejects_invalid_pagination_and_incompatible_modes(self):
        for options in (["--queue", "--offset", "-1"], ["--queue", "--offset", "100001"],
                        ["--queue", "--limit", "11"], ["--once", "--offset", "5"],
                        ["--queue", "--watch"]):
            with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(["--db", str(self.db), *options])
            self.assertEqual(error.exception.code, 2)

    def test_real_queue_returns_existing_cases_without_raw_html_or_database_writes(self):
        directory = self.root / "exports" / "repairs"
        directory.mkdir(parents=True)
        cases = [{"canonical_site_id": sid, "sites": [f"https://case-{sid}.test"], "roles": ["client"],
                  "wordpress": [{"site_id": sid, "state": "current_detected", "proof": {"observation_id": sid}}],
                  "signals": [{"observation_id": sid, "url": f"https://case-{sid}.test/contact/",
                               "observed_at": f"2020-01-0{sid}T00:00:00+00:00", "findings": [
                                   {"code": "http_page_missing", "summary": "Lien synthétique manquant"}]}],
                  "text": "<h1>Raw fixture HTML must stay local</h1>"} for sid in (1, 2)]
        (directory / "repairs.json").write_text(json.dumps({"generated_at": "2020-01-03T00:00:00+00:00", "sites": cases}))
        with patch.object(Store, "purge_raw", side_effect=AssertionError("No writable Store")):
            self.assertEqual(main(["--db", str(self.db), "--queue", "--limit", "1", "--offset", "0"],
                                  stdout=self.out, stderr=self.err), 0)
        packet = json.loads(self.out.getvalue())
        self.assertTrue(packet["available"])
        self.assertEqual(packet["total"], 2)
        self.assertEqual(len(packet["cases"]), 1)
        self.assertEqual(packet["next_offset"], 1)
        self.assertNotIn("Raw fixture HTML", self.out.getvalue())
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"], 0)

    def test_watch_emits_one_packet_and_persists_only_the_emitted_cursor(self):
        backend = SimpleNamespace(agent_brief=lambda *_: None, observation_detail=lambda *_: None)
        packet = brief("after", actionable=True, watch_reason="new_signals")
        with patch("wp_public_triage.agent_watch.wait_for_update", return_value=packet):
            self.assertEqual(self.run_cli(backend, "--watch", "--cursor-file", str(self.cursor)), 0)
        self.assertEqual(len(self.out.getvalue().splitlines()), 1)
        self.assertEqual(load_cursor(self.cursor, self.binding), "after")

    def test_stdout_failure_never_acknowledges_an_unemitted_brief(self):
        save_cursor(self.cursor, self.binding, "before")
        backend = SimpleNamespace(agent_brief=lambda *_, **__: brief("after"), observation_detail=lambda *_: None)

        class ClosedOutput:
            def write(self, _):
                raise BrokenPipeError("fixture output closed")

        self.out = ClosedOutput()
        self.assertEqual(self.run_cli(backend, "--cursor-file", str(self.cursor)), 2)
        self.assertEqual(load_cursor(self.cursor, self.binding), "before")

    def test_cursor_is_bound_to_exact_database_and_replacement_identity(self):
        save_cursor(self.cursor, self.binding, "c1")
        other = self.root / "other.sqlite3"
        with Store(other):
            pass
        with self.assertRaises(ValueError):
            load_cursor(self.cursor, _binding(other))
        changed = {**self.binding, "inode": self.binding["inode"] + 1}
        with self.assertRaises(ValueError):
            load_cursor(self.cursor, changed)

    def test_cursor_rejects_links_database_and_working_files(self):
        target = self.root / "target.json"
        target.write_text("{}")
        alias = self.root / "alias.json"
        alias.symlink_to(target)
        linked_parent = self.root / "linked-dir"
        linked_parent.symlink_to(self.root)
        hardlink = self.root / "hardlink.json"
        os.link(self.db, hardlink)
        for path in (alias, linked_parent / "target.json", self.db, hardlink,
                     Path(str(self.db) + "-wal"), Path(str(self.db) + ".lock")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                load_cursor(path, self.binding)

    def test_cursor_rejects_malformed_oversized_and_non_regular_input(self):
        for content in ("[]", "bad json", " " * 8193,
                        json.dumps({"version": "other", "database": self.binding, "cursor": "c"})):
            path = self.root / "bad.json"
            path.write_text(content)
            with self.subTest(content=content[:20]), self.assertRaises(ValueError):
                load_cursor(path, self.binding)
        with self.assertRaises(ValueError):
            load_cursor(self.root, self.binding)

    def test_missing_database_does_not_create_a_new_corpus(self):
        missing = self.root / "missing.sqlite3"
        backend = SimpleNamespace(agent_brief=lambda *_: None, observation_detail=lambda *_: None)
        with patch.dict(sys.modules, {"wp_public_triage.monitoring": backend}):
            self.assertEqual(main(["--db", str(missing)], stdout=self.out, stderr=self.err), 2)
        self.assertFalse(missing.exists())

    def test_real_backend_brief_delta_and_details_stay_readonly(self):
        from wp_public_triage.pipeline import configuration
        from wp_public_triage.storage import dumps
        date = "2020-01-01T00:00:00+00:00"
        with Store(self.db) as store:
            bid = store.create_batch(configuration(), source="import")
            org = store.agency("https://synthetic-client.test/", "Client synthétique")
            task = store.enqueue(bid, org, "https://synthetic-client.test/contact/", "client")
            store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                             (task, date, dumps({"status": 404, "text": "<h1>Synthetic fixture</h1>"}), "{}", "2099-01-01T00:00:00+00:00"))
            oid = store.one("SELECT MAX(id) n FROM observations")["n"]
            finding = {"triage": {"state": "needs_review"}, "findings": [
                {"code": "http_page_missing", "summary": "Page synthétique manquante", "evidence": []}]}
            store.db.execute("INSERT INTO front_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                             (oid, "front-fixture", date, dumps(finding)))
            plan = {"id": "fixture", "created_at": date, "updated_at": date,
                    "state": "complete", "finished_at": date, "steps": [], "priority_queue": []}
            store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", ("research:fixture", dumps(plan)))
            store.db.commit()
        with patch.object(Store, "purge_raw", side_effect=AssertionError("No writable Store")):
            self.assertEqual(main(["--db", str(self.db), "--cursor-file", str(self.cursor)],
                                  stdout=self.out, stderr=self.err), 0)
            first = json.loads(self.out.getvalue())
            self.assertEqual(first["state"], "complete")
            self.assertEqual(first["events"][0]["observation_id"], oid)
            self.out = io.StringIO()
            self.assertEqual(main(["--db", str(self.db), "--cursor-file", str(self.cursor)],
                                  stdout=self.out, stderr=self.err), 0)
            second = json.loads(self.out.getvalue())
            self.assertFalse(second["changed"])
            self.assertLess(len(self.out.getvalue().encode()), 600)
            self.out = io.StringIO()
            self.assertEqual(main(["--db", str(self.db), "--details", str(oid)],
                                  stdout=self.out, stderr=self.err), 0)
        detail = json.loads(self.out.getvalue())
        self.assertFalse(detail["raw_html_included"])
        self.assertNotIn("<h1>", self.out.getvalue())
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM site_notes")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"], 1)


if __name__ == "__main__":
    unittest.main()
