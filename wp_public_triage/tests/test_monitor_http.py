"""The monitoring routes remain small read-only views beside the live collector."""
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from wp_public_triage.server import ReviewServer
from wp_public_triage.storage import Store, dumps, now


class MonitorHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db = Path(self.directory.name) / "triage.sqlite3"
        with Store(self.db) as store:
            self.plan = {"id": "monitor-http-fixture", "created_at": now(),
                         "state": "complete", "updated_at": now(), "finished_at": now(),
                         "current": None, "steps": [], "priority_queue": [],
                         "last_inventory": {"count": 0, "eligible_wordpress_sites": 0,
                                            "checked_wordpress_sites": 0, "unchecked_wordpress_sites": 0},
                         "last_inventory_at": now()}
            store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)",
                             ("research:20261126-public-repairs", dumps(self.plan)))
            store.db.commit()
        self.server = ReviewServer(self.db, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host = "127.0.0.1:" + str(self.server.port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.finish_jobs()
        self.thread.join(timeout=2)
        self.directory.cleanup()

    def get(self, path, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        connection.request("GET", path, headers={"Host": self.host, **headers})
        response = connection.getresponse()
        body = response.read()
        result = response.status, dict(response.getheaders()), body
        connection.close()
        return result

    def test_monitor_summary_and_cursor_brief_are_readonly_and_do_not_leak_tokens(self):
        with patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not write")), \
                patch("wp_public_triage.dashboard.snapshot", side_effect=AssertionError("No corpus rebuild")):
            status, headers, raw = self.get("/api/monitor")
            summary = json.loads(raw)
            self.assertEqual(status, 200)
            self.assertEqual(summary["state"], "complete")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("csrf_token", summary)
            status, _, raw = self.get("/api/agent/brief")
            brief = json.loads(raw)
            self.assertEqual(status, 200)
            self.assertTrue(brief["terminal"])
            self.assertLessEqual(len(raw), 6144)
            self.assertNotIn("csrf_token", brief)
            status, _, repeated = self.get("/api/agent/brief?cursor=" + brief["cursor"])
            self.assertEqual(status, 200)
            repeated = json.loads(repeated)
            self.assertFalse(repeated["changed"])
            self.assertFalse(repeated.get("events", []))
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)

    def test_conditional_monitor_response_has_no_body(self):
        status, headers, body = self.get("/api/monitor")
        self.assertEqual(status, 200)
        self.assertTrue(body)
        self.assertTrue(headers["ETag"].startswith('"'))
        status, repeated_headers, body = self.get("/api/monitor", **{"If-None-Match": headers["ETag"]})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        self.assertEqual(repeated_headers["ETag"], headers["ETag"])

    def test_routes_keep_local_host_origin_and_input_guards(self):
        for path in ("/monitor", "/api/monitor", "/api/agent/brief", "/api/agent/queue", "/api/monitor/observation?id=1"):
            self.assertEqual(self.get(path, Host="foreign.example")[0], 403)
            self.assertEqual(self.get(path, Origin="https://foreign.example")[0], 403)
        for path in ("/api/agent/brief?limit=1000", "/api/agent/brief?limit=no",
                     "/api/agent/brief?cursor=bad", "/api/agent/queue?limit=1000", "/api/agent/queue?offset=-1", "/api/monitor/observation?id=-1",
                     "/api/monitor/observation?id=0", "/api/monitor/observation?id=9999999999999999999999"):
            self.assertEqual(self.get(path)[0], 400)

    def test_monitor_reads_committed_snapshot_while_writer_is_active(self):
        before = json.loads(self.get("/api/monitor")[2])
        with Store(self.db) as writer:
            writer.db.execute("BEGIN IMMEDIATE")
            changed = {**self.plan, "state": "error", "stop_reason": "Uncommitted fixture"}
            writer.db.execute("UPDATE metadata SET value=? WHERE key=?",
                              (dumps(changed), "research:20261126-public-repairs"))
            try:
                with patch.object(Store, "purge_raw", side_effect=AssertionError("Read-only")):
                    status, _, body = self.get("/api/monitor")
                    current = json.loads(body)
                    self.assertEqual(status, 200)
                    self.assertEqual(current["state"], before["state"])
                    self.assertEqual(current["revision"], before["revision"])
                writer.db.commit()
            finally:
                writer.db.rollback()
        after = json.loads(self.get("/api/monitor")[2])
        self.assertEqual(after["state"], "error")
        self.assertNotEqual(after["revision"], before["revision"])

    def test_detail_route_validates_id_and_passes_a_readonly_store(self):
        def detail(store, observation_id):
            self.assertTrue(store.readonly)
            self.assertEqual(observation_id, 7)
            return {"observation_id": observation_id, "findings": []}
        with patch("wp_public_triage.monitoring.observation_detail", side_effect=detail) as lookup:
            status, _, raw = self.get("/api/monitor/observation?id=7")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["observation_id"], 7)
            lookup.assert_called_once()

    def test_explicit_case_queue_is_small_and_does_not_trigger_analysis(self):
        with patch.object(Store, "purge_raw", side_effect=AssertionError("Read-only queue")), \
                patch("wp_public_triage.dashboard.snapshot", side_effect=AssertionError("No corpus rebuild")):
            status, _, raw = self.get("/api/agent/queue?limit=5&offset=0")
        self.assertEqual(status, 200)
        packet = json.loads(raw)
        self.assertFalse(packet["available"])
        self.assertLess(len(raw), 1024)

    def test_monitor_static_assets_are_served_without_requesting_the_corpus(self):
        for path, content_type in (("/monitor", "text/html"), ("/monitor/", "text/html"),
                                   ("/monitor.css", "text/css"), ("/monitor.js", "text/javascript"),
                                   ("/workspace.css", "text/css"), ("/workspace.js", "text/javascript")):
            with patch("wp_public_triage.server.snapshot", side_effect=AssertionError("No corpus request")):
                status, headers, body = self.get(path)
            self.assertEqual(status, 200)
            self.assertIn(content_type, headers["Content-Type"])
            self.assertTrue(body)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])


if __name__ == "__main__":
    unittest.main()
