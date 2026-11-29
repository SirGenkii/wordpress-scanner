"""Qualification locale : historique, dates, reprise et absence de collecte implicite."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage import qualification
from wp_public_triage.qualification import qualification_report, qualify_batch
from wp_public_triage.storage import Store, dumps, now


AGENCY = "https://agency.example/"
CLIENT = "https://client.example/"
OBSERVED_AT = "2020-01-02T03:04:05+00:00"


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in qualification tests"))
        self.network.start()
        self.batch = self.store.create_batch({"city": "Lyon", "max_cost_usd": "0.10"}, source="import")
        with self.store.transaction():
            self.agency_id = self.store.agency(AGENCY, "Agence synthétique")

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def observation(self, url=CLIENT, *, kind="client", agency_id=None, html=None, **extra):
        page = {"requested_url": url, "final_url": url, "fetched_at": OBSERVED_AT,
                "profile": "direct", "status": 200, "content_type": "text/html",
                "text": html if html is not None else '<title>Client</title><meta name="generator" content="WordPress 6.0">',
                "sha256": "synthetic-body-hash", "redirects": []}
        page.update(extra)
        with self.store.transaction():
            task_id = self.store.enqueue(self.batch, agency_id or self.agency_id, url, kind)
            self.store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (task_id,))
            cursor = self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                           (task_id, page["fetched_at"], dumps(page), "{}", "2099-01-01T00:00:00+00:00"))
        return cursor.lastrowid

    def test_existing_database_gains_additive_table_without_resetting_ledger(self):
        self.observation()
        call, _ = self.store.reserve_api(self.batch, "search", "fixture query", "0.002")
        self.store.finish_api(call["id"], result={"cost_usd": "0.002"})
        expected = self.store.api_totals()
        self.store.db.execute("DROP TABLE technical_analyses")
        self.store.db.commit()
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.api_totals(), expected)
        self.assertEqual(self.store.one("SELECT value FROM metadata WHERE key='schema_version'")["value"], "1")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations")["n"], 1)
        self.assertEqual(qualify_batch(self.store, self.batch)["analyses_created"], 1)

    def test_report_distinguishes_missing_analysis_and_missing_observation_without_writing(self):
        self.observation()
        with self.store.transaction():
            self.store.enqueue(self.batch, self.agency_id, "https://pending.example/", "client")
        before = self.store.db.total_changes
        report = qualification_report(self.store, self.batch)
        self.assertEqual(self.store.db.total_changes, before)
        self.assertEqual(report["summary"]["missing_analyses"], 1)
        self.assertEqual(report["summary"]["not_observed"], 1)
        self.assertEqual(report["summary"]["analyses"], 0)
        self.assertEqual(len(report["observations"]), 2)
        self.assertTrue(all(row["result"] is None for row in report["observations"]))
        self.assertEqual(report["observations"][1]["observation_id"], None)

    def test_analysis_preserves_source_dates_and_is_idempotent_without_network(self):
        observation_id = self.observation()
        summary = qualify_batch(self.store, self.batch)
        self.assertEqual(summary["analyses_created"], 1)
        self.assertEqual(summary["network_calls"], 0)
        row = qualification_report(self.store, self.batch)["observations"][0]
        self.assertEqual(row["observation_id"], observation_id)
        self.assertEqual(row["site"], CLIENT.rstrip("/"))
        self.assertEqual(row["observed_at"], OBSERVED_AT)
        self.assertEqual(row["result"]["observed_at"], OBSERVED_AT)
        self.assertNotEqual(row["analyzed_at"], OBSERVED_AT)
        self.assertEqual(row["observation_sha256"], "synthetic-body-hash")
        self.assertEqual(row["result"]["cms"]["name"], "WordPress")
        with patch("wp_public_triage.qualification.analyze_observation", side_effect=AssertionError("Existing analysis must be reused")):
            repeated = qualify_batch(self.store, self.batch)
        self.assertEqual(repeated["analyses_created"], 0)
        self.assertEqual(repeated["analyses_reused"], 1)
        self.assertEqual(qualification_report(self.store, self.batch)["observations"][0], row)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM http_calls")["n"], 0)

    def test_stop_and_resume_reuses_committed_observation(self):
        self.observation()
        self.observation("https://second.example/")
        partial = qualify_batch(self.store, self.batch, stop_after=1)
        self.assertEqual(partial["analyses_created"], 1)
        self.assertEqual(partial["missing_analyses"], 1)
        self.store.close()
        self.store = Store(self.path)
        resumed = qualify_batch(self.store, self.batch)
        self.assertEqual(resumed["analyses_created"], 1)
        self.assertEqual(resumed["analyses_reused"], 1)
        self.assertEqual(resumed["missing_analyses"], 0)

    def test_failed_later_analysis_does_not_rollback_previous_checkpoint(self):
        self.observation()
        self.observation("https://second.example/")
        real = qualification.analyze_observation
        calls = []
        def interrupted(page):
            calls.append(page)
            if len(calls) == 2:
                raise RuntimeError("Interruption synthétique")
            return real(page)
        with patch("wp_public_triage.qualification.analyze_observation", side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                qualify_batch(self.store, self.batch)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM technical_analyses")["n"], 1)
        resumed = qualify_batch(self.store, self.batch)
        self.assertEqual(resumed["analyses_created"], 1)
        self.assertEqual(resumed["analyses_reused"], 1)

    def test_same_site_two_agencies_keeps_separate_observations_and_results(self):
        first = self.observation()
        with self.store.transaction():
            second_agency = self.store.agency("https://agency-two.example/", "Deuxième agence")
        second = self.observation(agency_id=second_agency, html="<title>Autre observation</title>")
        summary = qualify_batch(self.store, self.batch)
        self.assertEqual(summary["analyses_created"], 2)
        rows = qualification_report(self.store, self.batch)["observations"]
        self.assertEqual({row["site"] for row in rows}, {CLIENT.rstrip("/")})
        self.assertEqual({row["observation_id"] for row in rows}, {first, second})
        self.assertEqual(len({row["analysis_id"] for row in rows}), 2)
        self.assertNotEqual(rows[0]["result"]["cms"], rows[1]["result"]["cms"])

    def test_expired_raw_does_not_erase_previous_analysis_or_review(self):
        observation_id = self.observation()
        agency_observation = self.observation(AGENCY, kind="agency")
        with self.store.transaction():
            relation = self.store.claim(self.agency_id, agency_observation,
                                        {"url": CLIENT, "href": CLIENT, "state": "candidate", "locator": "/a[1]"})
        self.store.review(relation, "rejected", "Décision humaine synthétique à préserver")
        reviews = self.store.rows("SELECT * FROM reviews")
        claims = self.store.rows("SELECT * FROM claims")
        qualify_batch(self.store, self.batch)
        original = self.store.rows("SELECT * FROM technical_analyses")
        expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at=? WHERE id=?", (expired, observation_id))
        self.store.purge_raw()
        self.assertEqual(qualify_batch(self.store, self.batch)["analyses_reused"], 1)
        self.assertEqual(self.store.rows("SELECT * FROM technical_analyses"), original)
        received = []
        def next_version(page):
            received.append(page)
            return {"analyzer_version": "test-next", "cms": {"state": "unknown", "name": None},
                    "public_state": {"state": "unknown", "coverage": "expired"}}
        with patch("wp_public_triage.qualification.ANALYZER_VERSION", "test-next"), patch("wp_public_triage.qualification.analyze_observation", side_effect=next_version):
            self.assertEqual(qualify_batch(self.store, self.batch)["analyses_created"], 1)
            history = qualification_report(self.store, self.batch)["observations"][0]["history"]
        self.assertTrue(received[0]["raw_expired"])
        self.assertNotIn("text", received[0])
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["result"]["cms"]["name"], "WordPress")
        self.assertEqual(self.store.rows("SELECT * FROM reviews"), reviews)
        self.assertEqual(self.store.rows("SELECT * FROM claims"), claims)

    def test_open_connection_respects_expiration_without_reading_old_body(self):
        observation_id = self.observation()
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (observation_id,))
        qualify_batch(self.store, self.batch)
        result = qualification_report(self.store, self.batch)["observations"][0]["result"]
        self.assertNotEqual(result["cms"]["name"], "WordPress")

    def test_agency_observations_are_not_client_cms_evidence(self):
        self.observation(AGENCY, kind="agency")
        summary = qualify_batch(self.store, self.batch)
        self.assertEqual(summary["client_tasks"], 0)
        self.assertEqual(summary["analyses_created"], 0)
        self.assertEqual(qualification_report(self.store, self.batch)["observations"], [])

    def test_invalid_batch_stop_or_analyzer_version_does_not_write_results(self):
        self.observation()
        for value in (0, -1, True, 1.5):
            with self.subTest(stop_after=value), self.assertRaises(ValueError):
                qualify_batch(self.store, self.batch, stop_after=value)
        with self.assertRaises(ValueError):
            qualification_report(self.store, "missing-batch")
        with patch("wp_public_triage.qualification.analyze_observation", return_value={"analyzer_version": "wrong"}):
            with self.assertRaises(ValueError):
                qualify_batch(self.store, self.batch)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM technical_analyses")["n"], 0)


if __name__ == "__main__":
    unittest.main()
