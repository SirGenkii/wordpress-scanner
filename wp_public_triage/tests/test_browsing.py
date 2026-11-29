"""Browser job checkpoints/provenance tested without any target network access."""
from copy import deepcopy
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.browsing import (BROWSER_LIMITS, analyze_browser_batch, artifact_root,
                                      browser_report, create_browser_check, run_browser_check,
                                      screenshot_path, purge_browser_artifacts)
from wp_public_triage.dashboard import snapshot, site_detail
from wp_public_triage.pipeline import configuration, run_batch
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, AGENCY_B, FakeCollector, fixtures


def capture(url, **changes):
    result = {"renderer_version": "browser-1", "requested_url": url, "final_url": url,
              "observed_at": now(), "state": "observed", "browser_version": "synthetic",
              "isolation": {"network_namespace": True, "chromium_sandbox": True},
              "coverage": {"complete": True, "reasons": [], "policy_blocked": 0, "refused": 0, "budget_blocked": 0},
              "dom": {"title": "Page synthétique", "visible_text": "Contenu synthétique normal et visible dans cette page de test.",
                      "headings": [{"tag": "h1", "text": "Maison Acme", "editorial": False, "hidden": False}],
                      "visible_element_count": 10, "body_text_length": 100, "visible_image_count": 0,
                      "canvas_count": 0, "video_count": 0, "broken_images": [], "viewport_width": 1280,
                      "viewport_height": 900, "document_width": 1280, "document_height": 1000, "ready_state": "complete"},
              "page_errors": [], "console_errors": [], "resources": [], "screenshot": None, "limitations": []}
    result.update(changes)
    return result


class BrowsingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in browser job fixtures"))
        self.network.start()
        self.parent = self.store.create_batch(configuration(), source="import")
        for url in (AGENCY_A, AGENCY_B):
            self.store.add_discovery(self.parent, "import", "fixture", {"url": url})
        run_batch(self.store, self.parent, collector=FakeCollector(fixtures((AGENCY_A, AGENCY_B))), progress=lambda _: None)
        qualify_batch(self.store, self.parent)
        self.site = snapshot(self.store)["sites"][0]["site_id"]

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def run_job(self, batch, renderer, **kwargs):
        return run_browser_check(self.store, batch, renderer=renderer, progress=lambda _: None, **kwargs)

    def test_capture_is_distinct_and_preserves_all_relations_decisions_and_html(self):
        relation = self.store.one("SELECT id FROM relations WHERE site_id=?", (self.site,))
        self.store.review(relation["id"], "rejected", "Décision humaine conservée")
        old = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("claims", "reviews", "observations", "technical_analyses")}
        job = create_browser_check(self.store, self.parent, [self.site])
        self.assertEqual(len(self.store.batch(job)["config"]["refresh_selections"][0]["relation_ids"]), 2)
        self.run_job(job, lambda url, **_: capture(url))
        for table, rows in old.items():
            self.assertEqual(rows, self.store.rows("SELECT * FROM " + table + " ORDER BY id"))
        data = site_detail(self.store, "all", self.site)
        self.assertEqual(data["site"]["browser"]["capture"]["state"], "observed")
        self.assertEqual(len(data["relations"]), 2)
        self.assertNotIn(job, {row["id"] for row in snapshot(self.store)["batches"]})
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_complete_resume_does_not_render_or_add_observations(self):
        job = create_browser_check(self.store, self.parent, [self.site])
        called = []
        def renderer(url, **kwargs):
            called.append(url)
            kwargs["before_request"](url)
            return capture(url)
        self.run_job(job, renderer)
        before = self.store.rows("SELECT * FROM browser_observations")
        self.run_job(job, lambda *_, **__: self.fail("A completed observation was repeated"))
        self.assertEqual(len(called), 1)
        self.assertEqual(before, self.store.rows("SELECT * FROM browser_observations"))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (job,))["n"], 1)
        self.assertEqual(analyze_browser_batch(self.store, job)["analyses_created"], 0)

    def test_global_selection_from_distinct_sources_shares_one_budget_and_resumes(self):
        agency = "https://agency-c.example/"
        other = self.store.create_batch(configuration(city="Grenoble"), source="import")
        self.store.add_discovery(other, "import", "fixture", {"url": agency})
        pages = {}
        for url, page in fixtures((agency,)).items():
            page = {**page}
            for key in ("requested_url", "final_url", "text"):
                page[key] = page[key].replace("client.example", "other-client.example")
            pages[url.replace("client.example", "other-client.example")] = page
        run_batch(self.store, other, collector=FakeCollector(pages), progress=lambda _: None)
        second_site = self.store.one("SELECT id FROM sites WHERE identity_key='https://other-client.example'")["id"]
        old = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id")
               for table in ("claims", "observations", "technical_analyses", "reviews")}
        job = create_browser_check(self.store, "all", [self.site, second_site])
        config = self.store.batch(job)["config"]
        self.assertEqual(config["selection_scope"], "global_corpus")
        self.assertEqual(set(config["provenance_batch_ids"]), {self.parent, other})
        self.assertEqual(len(config["refresh_selections"]), 2)
        self.assertEqual(config["max_gets"], BROWSER_LIMITS["max_gets"])
        config["max_gets"] = 2
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), job))
        limits = []

        def renderer(url, **kwargs):
            limits.append(kwargs["max_requests"])
            kwargs["before_request"](url)
            return capture(url)

        self.assertEqual(self.run_job(job, renderer, stop_after=1)["batch"]["state"], "paused")
        self.assertEqual(self.run_job(job, renderer)["batch"]["state"], "complete")
        self.assertEqual(limits, [2, 1])
        self.run_job(job, lambda *_, **__: self.fail("Completed global selection rendered again"))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (job,))["n"], 2)
        for table, rows in old.items():
            self.assertEqual(rows, self.store.rows("SELECT * FROM " + table + " ORDER BY id"))
        # Re-observation may use a global browser parent, but only its own sites.
        subset = create_browser_check(self.store, job, [second_site])
        self.assertEqual(len(self.store.batch(subset)["config"]["refresh_selections"]), 1)
        self.assertEqual(self.store.batch(subset)["config"]["parent_batch_id"], job)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_browser_export_keeps_selected_sites_original_claims_and_its_own_capture(self):
        from wp_public_triage.exporting import export_batch
        first = create_browser_check(self.store, "all", [self.site])
        self.run_job(first, lambda url, **_: capture(url, dom={"title": "First capture"}))
        second = create_browser_check(self.store, "all", [self.site])
        self.run_job(second, lambda url, **_: capture(url, dom={"title": "Newer capture"}))
        changes = self.store.db.total_changes
        output = Path(self.temp.name) / "export"
        export_batch(self.store, first, output)
        report = json.loads((output / "corpus.json").read_text())
        self.assertEqual(len(report["sites"]), 1)
        site = report["sites"][0]
        self.assertEqual(site["site_id"], self.site)
        self.assertEqual(site["scope"], "selected_corpus_context")
        self.assertEqual(site["browser"]["capture"]["dom"]["title"], "First capture")
        self.assertEqual(site["browser"]["batch_id"], first)
        self.assertEqual(len(report["relations"]), 2)
        self.assertEqual({claim["batch_id"] for relation in report["relations"] for claim in relation["claims"]}, {self.parent})
        self.assertEqual(report["agencies"], [])
        with (output / "sites.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 1)
        self.assertEqual(self.store.db.total_changes, changes)

    def test_unavailable_environment_is_pending_and_can_resume_without_new_quota(self):
        job = create_browser_check(self.store, self.parent, [self.site])
        result = self.run_job(job, lambda url, **_: capture(url, state="unavailable", error="Dependency unavailable"))
        self.assertEqual(result["batch"]["state"], "paused")
        self.assertEqual(browser_report(self.store, job)["summary"]["observations"], 0)
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?", (job,))["attempts"], 0)
        self.run_job(job, lambda url, **_: capture(url))
        self.assertEqual(self.store.batch(job)["state"], "complete")

    def test_interrupted_task_keeps_attempt_and_get_budget(self):
        job = create_browser_check(self.store, self.parent, [self.site])
        def interrupt(url, **kwargs):
            kwargs["before_request"](url)
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_job(job, interrupt)
        elapsed = self.store.batch(job)["elapsed_seconds"]
        self.run_job(job, lambda url, **_: capture(url))
        self.assertGreaterEqual(self.store.batch(job)["elapsed_seconds"], elapsed)
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?", (job,))["attempts"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (job,))["n"], 1)

    def test_recent_browser_refusal_is_reused_with_original_date_without_render(self):
        old_date = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
        first = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(first, lambda url, **_: capture(url, state="blocked", observed_at=old_date, error="Refus HTTP 403"))
        second = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(second, lambda *_, **__: self.fail("Refusal was retried"))
        row = browser_report(self.store, second)["observations"][0]
        self.assertEqual(row["observed_at"], old_date)
        self.assertTrue(row["capture"]["origin_browser_observation_id"])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (second,))["n"], 0)

    def test_partial_transport_failure_does_not_cancel_an_older_refusal(self):
        from wp_public_triage.browsing import _record
        old_date = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
        first = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(first, lambda url, **_: capture(url, state="blocked", observed_at=old_date, error="Refus HTTP 403"))
        partial = create_browser_check(self.store, self.parent, [self.site])
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (partial,))
        _record(self.store, task, capture(task["url"], state="partial", resources=[{"resource_type": "document", "status": None, "error": "DNS unavailable", "decision": "refused"}]))
        third = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(third, lambda *_, **__: self.fail("Transport error erased a recent refusal"))
        self.assertEqual(browser_report(self.store, third)["observations"][0]["observed_at"], old_date)

    def test_report_and_attachment_do_not_reanalyze_or_render(self):
        job = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(job, lambda url, **_: capture(url))
        before = self.store.db.total_changes
        with patch("wp_public_triage.browser_analysis.analyze_browser", side_effect=AssertionError("No analysis on read")):
            browser_report(self.store, job)
            snapshot(self.store)
            site_detail(self.store, self.parent, self.site)
        self.assertEqual(self.store.db.total_changes, before)

    def test_limits_cannot_be_raised_and_unknown_sites_are_not_destinations(self):
        for ids in ([], [self.site] * 6, [True], [999999]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                create_browser_check(self.store, self.parent, ids)
        job = create_browser_check(self.store, self.parent, [self.site])
        config = self.store.batch(job)["config"]
        config["max_gets"] = BROWSER_LIMITS["max_gets"] + 1
        self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), job)); self.store.db.commit()
        with self.assertRaises(ValueError):
            self.run_job(job, lambda *_, **__: self.fail("Invalid budget reached renderer"))

    def test_screenshot_access_requires_allowed_path_hash_and_retention_date(self):
        job = create_browser_check(self.store, self.parent, [self.site])
        # A fixture byte sequence with the PNG signature is sufficient to test
        # artifact access; this is not an image/visual quality assertion.
        data = b"\x89PNG\r\n\x1a\nsynthetic fixture"
        folder = artifact_root(self.store) / job; folder.mkdir(parents=True)
        path = folder / "screenshot.png"; path.write_bytes(data)
        self.run_job(job, lambda url, **_: capture(url, screenshot={"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}))
        row = browser_report(self.store, job)["observations"][0]
        self.assertEqual(screenshot_path(self.store, row["observation_id"]), path)
        path.write_bytes(b"replaced")
        with self.assertRaises(ValueError): screenshot_path(self.store, row["observation_id"])
        path.write_bytes(data)
        self.store.db.execute("UPDATE browser_observations SET artifacts_expires_at='2000-01-01T00:00:00+00:00'");self.store.db.commit()
        with self.assertRaises(ValueError): screenshot_path(self.store, row["observation_id"])
        self.assertEqual(purge_browser_artifacts(self.store), 1)
        self.assertFalse(path.exists())
        self.assertTrue(browser_report(self.store, job)["observations"][0]["capture"]["screenshot"]["sha256"])

    def test_reusing_refusal_preserves_artifact_expiration(self):
        first = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(first, lambda url, **_: capture(url, state="blocked", error="Refus HTTP 403"))
        expiry = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        self.store.db.execute("UPDATE browser_observations SET artifacts_expires_at=?", (expiry,));self.store.db.commit()
        second = create_browser_check(self.store, self.parent, [self.site])
        self.run_job(second, lambda *_, **__: self.fail("Unexpected network"))
        row = self.store.one("SELECT artifacts_expires_at FROM browser_observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (second,))
        self.assertEqual(row["artifacts_expires_at"], expiry)


if __name__ == "__main__":
    unittest.main()
