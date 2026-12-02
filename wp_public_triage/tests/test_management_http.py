"""Private web administration is authenticated, CSRF protected and asynchronous."""
import base64
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import bcrypt
from cryptography.fernet import Fernet
from wp_public_triage.analysis_export import build_analysis_archive
from wp_public_triage.management import _save, get_job
from wp_public_triage.server import ReviewServer
from wp_public_triage.storage import Store


class ManagementHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "triage.sqlite3"
        with Store(self.db):
            pass
        self.environment = patch.dict(os.environ, {"WP_VAULT_KEY": Fernet.generate_key().decode(),
            "WP_LEGACY_CREDENTIALS_FILE": str(Path(self.tmp.name) / "missing.env"),
            "DATAFORSEO_LOGIN": "", "DATAFORSEO_PASSWORD": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        password_hash = bcrypt.hashpw(b"owner-password", bcrypt.gensalt(rounds=4)).decode()
        self.auth = "Basic " + base64.b64encode(b"owner:owner-password").decode()
        self.server = ReviewServer(self.db, port=0, public_url="https://scanner.example", http_auth="owner:" + password_hash)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.finish_jobs()
        self.thread.join(timeout=2)

    def request(self, path, data=None, *, auth=True, csrf=True, **extra):
        headers = {"Host": "127.0.0.1:" + str(self.server.port), **extra}
        if auth:
            headers["Authorization"] = self.auth
        if data is not None:
            headers["Content-Type"] = "application/json"
            if csrf:
                headers["X-CSRF-Token"] = self.server.csrf_token
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        connection.request("POST" if data is not None else "GET", path,
                           body=json.dumps(data) if data is not None else None, headers=headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def test_all_corpus_settings_and_download_routes_require_authentication(self):
        for path in ("/", "/corpus", "/monitor", "/prospects", "/prospects.css", "/prospects.js", "/anomalies", "/availability.css", "/availability.js", "/workspace.css", "/workspace.js", "/api/manage/bootstrap", "/api/manage/settings",
                     "/api/manage/jobs", "/api/manage/inventory-history", "/api/manage/prospects", "/api/manage/availability", "/api/manage/exports/download?id=" + "a" * 32):
            status, headers, body = self.request(path, auth=False)
            self.assertEqual(status, 401, path)
            self.assertIn("Basic", headers["WWW-Authenticate"])
            self.assertNotIn(self.server.csrf_token.encode(), body)
        self.assertEqual(self.request("/healthz", auth=False)[0], 200)

    def test_inventory_history_is_bounded_authenticated_and_read_only(self):
        with Store(self.db) as store:
            with store.transaction():
                store.db.execute("INSERT INTO metadata(key,value) VALUES ('managed_inventory',?)", (json.dumps({
                    "generated_at": "2026-11-30T10:00:00+00:00",
                    "summary": {"eligible_wordpress_sites": 42, "checked_wordpress_sites": 10,
                                "unexpected_source": "MUST_NOT_LEAK", "count": 5}}),))
        for path in ("/api/manage/inventory-history?limit=-1", "/api/manage/inventory-history?limit=0",
                     "/api/manage/inventory-history?limit=9999", "/api/manage/inventory-history?limit=1&limit=2",
                     "/api/manage/inventory-history?unknown=1"):
            self.assertEqual(self.request(path)[0], 400, path)
        with patch.object(Store, "purge_raw", side_effect=AssertionError("History must be read only")):
            status, _, raw = self.request("/api/manage/inventory-history?limit=5")
        self.assertEqual(status, 200)
        packet = json.loads(raw)
        self.assertTrue(packet["available"])
        self.assertEqual(packet["points"][-1]["summary"]["eligible_wordpress_sites"], 42)
        self.assertIsNone(packet["points"][-1]["summary"]["checked_wordpress_sites_total"])
        self.assertNotIn(b"MUST_NOT_LEAK", raw)
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)

    def test_availability_route_is_bounded_authenticated_and_read_only(self):
        for path in ("/anomalies", "/anomalies/", "/availability.css", "/availability.js"):
            self.assertEqual(self.request(path)[0], 200)
        for query in ("limit=0", "limit=101", "offset=-1", "category=security", "period=unknown",
                      "period=all&period=recent", "unknown=1"):
            self.assertEqual(self.request("/api/manage/availability?" + query)[0], 400, query)
        with patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not mutate")), \
                patch("wp_public_triage.server.snapshot", side_effect=AssertionError("No full corpus snapshot")):
            status, headers, raw = self.request("/api/manage/availability")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        packet = json.loads(raw)
        self.assertEqual(packet["total"], 0)
        self.assertEqual(packet["sites"], [])
        self.assertEqual(packet["counts"], {"server": 0, "temporary": 0, "missing": 0})
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)

    def test_prospects_route_is_bounded_read_only_and_serves_distinct_view(self):
        self.assertEqual(self.request("/prospects")[0], 200)
        for path in ("/api/manage/prospects?limit=-1", "/api/manage/prospects?limit=101",
                     "/api/manage/prospects?offset=-1", "/api/manage/prospects?limit=25&limit=50",
                     "/api/manage/prospects?channel=errors", "/api/manage/prospects?order=severity",
                     "/api/manage/prospects?incident=yes"):
            self.assertEqual(self.request(path)[0], 400, path)
        with patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not mutate")), \
                patch("wp_public_triage.server.snapshot", side_effect=AssertionError("Prospects must not load corpus")):
            status, _, raw = self.request("/api/manage/prospects?limit=25")
        self.assertEqual(status, 200)
        packet = json.loads(raw)
        self.assertEqual(packet["total"], 0)
        self.assertEqual(packet["prospects"], [])
        self.assertIsNone(packet["next_offset"])
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)

    def test_bootstrap_and_all_reads_are_readonly_and_never_return_provider_values(self):
        with patch.object(Store, "purge_raw", side_effect=AssertionError("GET must not mutate")):
            for path in ("/api/manage/bootstrap", "/api/manage/jobs", "/api/manage/campaigns",
                         "/api/manage/exports", "/api/manage/settings", "/api/manage/incidents?group=priority"):
                status, headers, body = self.request(path)
                self.assertEqual(status, 200, path)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertNotIn(b"owner-password", body)
        status, _, body = self.request("/api/manage/bootstrap")
        self.assertEqual(json.loads(body)["csrf_token"], self.server.csrf_token)

    def test_public_https_origin_is_explicit_and_forwarded_headers_do_not_bypass_it(self):
        self.assertEqual(self.request("/api/manage/bootstrap", Host="scanner.example", Origin="https://scanner.example")[0], 200)
        self.assertEqual(self.request("/api/manage/bootstrap", Host="scanner.example", Origin="https://foreign.example")[0], 403)
        self.assertEqual(self.request("/api/manage/bootstrap", Host="foreign.example", **{"X-Forwarded-Host": "scanner.example"})[0], 403)
        self.assertEqual(self.request("/api/manage/bootstrap", Host="scanner.example", Origin="http://scanner.example")[0], 403)

    def test_mutations_need_csrf_and_create_one_durable_job_without_network(self):
        payload = {"name": "Pilote", "channel": "agency", "cities": ["Lyon"], "idempotency_key": "test-intent-1"}
        self.assertEqual(self.request("/api/manage/campaigns", payload, csrf=False)[0], 403)
        with patch.object(self.server, "start_refresh", side_effect=AssertionError("Only queue work")) as legacy_runner:
            first = self.request("/api/manage/campaigns", payload)
            second = self.request("/api/manage/campaigns", payload)
            legacy_runner.assert_not_called()
        self.assertEqual((first[0], second[0]), (202, 202))
        self.assertEqual(json.loads(first[2])["result"]["id"], json.loads(second[2])["result"]["id"])
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'management_job:%'")["n"], 1)
            self.assertEqual(store.api_totals()["calls"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"], 0)

    def test_credentials_can_be_replaced_and_disabled_but_never_read_back(self):
        data = {"provider": "dataforseo", "login": "fixture-login", "password": "fixture-api-secret"}
        status, _, body = self.request("/api/manage/settings/providers", data)
        self.assertEqual(status, 200)
        self.assertNotIn(b"fixture-api-secret", body)
        self.assertNotIn(b"fixture-login", body)
        self.assertTrue(json.loads(body)["providers"]["configured"][0]["configured"])
        self.assertNotIn(b"fixture-api-secret", self.request("/api/manage/bootstrap")[2])
        status, _, body = self.request("/api/manage/settings/providers", {"provider": "dataforseo", "action": "disable"})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["providers"]["configured"][0]["configured"])

    def test_limits_control_returns_usage_and_preserves_historical_registry(self):
        status, _, raw = self.request("/api/manage/settings/limits", {"daily_api_usd": "0.02", "daily_api_calls": 50, "paused": True})
        self.assertEqual(status, 200)
        value = json.loads(raw)["limits"]
        self.assertTrue(value["paused"])
        self.assertEqual(value["timezone"], "UTC")
        self.assertEqual(value["api_totals"]["calls"], 0)
        self.assertEqual(self.request("/api/manage/settings/limits", {"paused": "false"})[0], 400)

    def test_public_http_concurrency_is_authenticated_csrf_guarded_and_changes_no_work(self):
        path = "/api/manage/settings/limits"
        payload = {"public_http_concurrency": 2}
        self.assertEqual(self.request(path, payload, auth=False)[0], 401)
        self.assertEqual(self.request(path, payload, csrf=False)[0], 403)
        with patch.object(self.server, "start_refresh", side_effect=AssertionError("Settings must not start collection")):
            status, _, raw = self.request(path, payload)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["limits"]["public_http_concurrency"], 2)
        for value in (True, 0, 5, "2", None):
            with self.subTest(value=value):
                self.assertEqual(self.request(path, {"public_http_concurrency": value})[0], 400)
        status, _, raw = self.request("/api/manage/settings")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["limits"]["public_http_concurrency"], 2)
        with Store(self.db, readonly=True) as store:
            self.assertEqual(store.api_totals()["calls"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM observations")["n"], 0)
            self.assertEqual(store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'management_job:%'")["n"], 0)

    def test_completed_archive_streams_as_attachment_and_invalid_paths_are_rejected(self):
        status, _, raw = self.request("/api/manage/exports", {"scope": "all", "include_html": False})
        self.assertEqual(status, 202)
        job_id = json.loads(raw)["result"]["id"]
        with Store(self.db) as store:
            job = get_job(store, job_id)
            result = build_analysis_archive(store, job_id, job["payload"])
            job.update(state="complete", result=result)
            with store.transaction():
                _save(store, job)
        status, headers, archive = self.request("/api/manage/exports/download?id=" + job_id)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertTrue(archive.startswith(b"PK"))
        self.assertEqual(self.request("/api/manage/exports/download?id=../../private/providers.enc")[0], 400)

    def test_public_bind_is_refused_without_https_origin_and_htpasswd(self):
        for kwargs in ({"host": "0.0.0.0", "http_auth": ""},
                       {"host": "0.0.0.0", "public_url": "https://scanner.example", "http_auth": ""},
                       {"public_url": "http://scanner.example", "http_auth": ""},
                       {"http_auth": "owner:plaintext-secret"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReviewServer(self.db, port=0, **kwargs)


if __name__ == "__main__":
    unittest.main()
