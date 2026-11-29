"""Saved analyses and bounded checks on synthetic pages, never real targets."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.collection import CSS_ACCEPT, SCRIPT_ACCEPT
from wp_public_triage.front import (
    analyze_front_batch, attach_front, create_front_check, front_report, run_front_check,
)
from wp_public_triage.front_analysis import FRONT_ANALYZER_VERSION
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.refresh import REFRESH_LIMITS, run_refresh
from wp_public_triage.storage import Store, dumps, now, site_key
from wp_public_triage.tests.test_pipeline import FakeCollector as PageCollector, html_page


AGENCY = "https://agency.example/"
CLIENT = "https://client.example/"
NORMAL = "Notre entreprise présente ses prestations, son équipe et ses réalisations locales. Contactez-nous pour en savoir davantage."


class FakeCollector(PageCollector):
    def __init__(self, pages):
        super().__init__(pages)
        self.accepts = []

    def __call__(self, url, *, seconds, max_requests, before_request, accept=None):
        self.accepts.append((url, accept))
        page = super().__call__(url, seconds=seconds, max_requests=max_requests, before_request=before_request)
        if accept is not None:
            page["request_accept"] = accept
        return page


class FrontTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in front fixtures"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def response(self, url=CLIENT, text=None, **extra):
        return html_page(url, text if text is not None else '<title>Entreprise locale</title><p>' + NORMAL + '</p>', fetched_at=now(), **extra)

    def parent(self, urls=(CLIENT,), text=None):
        batch = self.store.create_batch(configuration(), source="import")
        with self.store.transaction():
            agency = self.store.agency(AGENCY, "Agence de fixture")
            task_id = self.store.enqueue(batch, agency, AGENCY, "agency")
        task = self.store.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        source = record_page(self.store, task, self.response(AGENCY, '<h1>Agence WordPress</h1>'))
        sites = []
        for url in urls:
            with self.store.transaction():
                self.store.claim(agency, source, {"url": url, "state": "candidate", "source_url": AGENCY,
                                                "locator": "fixture/reference", "context": "Référence déclarée synthétique"})
                task_id = self.store.enqueue(batch, agency, url, "client", parent_task_id=task["id"])
            record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task_id,)), self.response(url, text))
            sites.append(self.store.one("SELECT id FROM sites WHERE identity_key=?", (site_key(url),))["id"])
        return batch, sites

    def check(self, parent, sites):
        return create_front_check(self.store, parent, sites)

    def run_fixture(self, batch, collector, **options):
        return run_front_check(self.store, batch, collector=collector, progress=lambda _: None, **options)

    def client_task(self, batch):
        return self.store.one("SELECT * FROM tasks WHERE batch_id=? AND kind='client' ORDER BY id", (batch,))

    def pages_with_assets(self, url=CLIENT, *, css_status=200, js_content_type="text/javascript"):
        return {
            url: self.response(url, '<meta name="generator" content="WordPress 6.8"><link rel="stylesheet" href="/main.css">'
                               '<script src="/app.js"></script><p>' + NORMAL + '</p>'),
            url + "main.css": self.response(url + "main.css", 'body { color: black; }', content_type="text/css", status=css_status),
            url + "app.js": self.response(url + "app.js", 'window.example = true;', content_type=js_content_type),
        }

    def config(self, batch, **changes):
        config = self.store.batch(batch)["config"]
        config.update(changes)
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch))

    def test_local_analysis_is_versioned_immutable_resumable_and_never_collects(self):
        parent, _ = self.parent((CLIENT, "https://other.example/"), '<h1>Error establishing a database connection</h1>')
        observation = self.store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client' ORDER BY o.id", (parent,))
        with self.store.transaction():
            self.store.db.execute("INSERT INTO front_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)", (observation["id"], "old-front", now(), dumps({"old": True})))
        with patch("wp_public_triage.front.collect_page", side_effect=AssertionError("No implicit collection")):
            first = analyze_front_batch(self.store, parent, stop_after=1)
            self.assertEqual(first["analyses_created"], 1)
            self.assertEqual(first["network_calls"], 0)
            old = self.store.rows("SELECT * FROM front_analyses ORDER BY id")
            resumed = analyze_front_batch(self.store, parent)
            self.assertEqual(resumed["analyses_created"], 1)
            self.assertEqual(resumed["analyses_reused"], 1)
            self.assertEqual(analyze_front_batch(self.store, parent)["analyses_created"], 0)
        for row in old:
            self.assertEqual(row, self.store.one("SELECT * FROM front_analyses WHERE id=?", (row["id"],)))
        report = front_report(self.store, parent)
        self.assertEqual(report["summary"]["triage_states"], {"needs_review": 2})
        self.assertEqual(len(report["observations"][0]["history"]), 2)
        self.assertEqual(report["observations"][0]["findings"][0]["observed_at"], report["observations"][0]["observed_at"])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM http_calls")["n"], 0)

    def test_expired_raw_creates_unknown_but_does_not_erase_existing_analysis(self):
        parent, _ = self.parent((CLIENT, "https://other.example/"), '<h1>There has been a critical error on this website.</h1>')
        analyze_front_batch(self.store, parent, stop_after=1)
        old = self.store.one("SELECT * FROM front_analyses")
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00'")
        analyze_front_batch(self.store, parent)
        self.assertEqual(self.store.one("SELECT * FROM front_analyses WHERE id=?", (old["id"],)), old)
        rows = front_report(self.store, parent)["observations"]
        self.assertEqual([row["triage"]["state"] for row in rows], ["needs_review", "unknown"])
        self.assertIn("expiré", rows[-1]["result"]["public_state"]["reason"])

    def test_reports_and_attach_are_read_only_and_choose_displayed_observation(self):
        parent, sites = self.parent(text='<h1>Site en maintenance</h1>')
        analyze_front_batch(self.store)
        old_observation = front_report(self.store, parent)["observations"][0]["observation_id"]
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector({CLIENT: self.response()}))
        new_observation = front_report(self.store, check)["observations"][0]["observation_id"]
        before = self.store.db.total_changes
        with patch("wp_public_triage.front.analyze_front", side_effect=AssertionError("Read only")):
            state = attach_front(self.store, {"sites": [{"site": site_key(CLIENT), "observation_id": old_observation},
                                                        {"site": site_key(CLIENT), "observation_id": new_observation}]})
            self.assertEqual(state["sites"][0]["front"]["triage"]["state"], "needs_review")
            self.assertEqual(state["sites"][1]["front"]["triage"]["state"], "no_signal")
            front_report(self.store)
        self.assertEqual(before, self.store.db.total_changes)
        self.assertEqual(state["sites"][0]["front"]["analyzer_version"], FRONT_ANALYZER_VERSION)
        self.assertIn("limitations", state["sites"][0]["front"])
        self.assertEqual(len(state["sites"][1]["front_observations"]), 2)
        self.assertEqual(state["front"]["visible_sites"], 1)
        self.assertEqual(state["front"]["visible_triage_states"], {"no_signal": 1})

    def test_empty_global_report_and_unanalyzed_new_visit_do_not_borrow_old_result(self):
        self.assertEqual(analyze_front_batch(self.store)["analyses_created"], 0)
        self.assertEqual(attach_front(self.store, {"sites": []})["front"]["client_tasks"], 0)
        parent, sites = self.parent(text='<h1>Hacked by Example</h1>')
        analyze_front_batch(self.store, parent)
        check = self.check(parent, sites)
        task = self.client_task(check)
        new_observation = record_page(self.store, task, self.response())
        state = attach_front(self.store, {"sites": [{"site": site_key(CLIENT), "observation_id": new_observation}]})
        self.assertEqual(state["sites"][0]["front"]["triage"]["state"], "not_analyzed")
        self.assertIsNone(state["sites"][0]["front"]["analysis_id"])
        self.assertEqual(state["sites"][0]["front"]["findings"], [])

    def test_explicit_check_fetches_declared_assets_and_keeps_them_out_of_html_observations(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        old_claims = self.store.rows("SELECT * FROM claims")
        pages = self.pages_with_assets(css_status=404, js_content_type="text/html")
        collector = FakeCollector(pages)
        result = self.run_fixture(check, collector)
        self.assertEqual(collector.calls, [CLIENT, CLIENT + "main.css", CLIENT + "app.js"])
        self.assertEqual(collector.accepts, [(CLIENT, None), (CLIENT + "main.css", CSS_ACCEPT), (CLIENT + "app.js", SCRIPT_ACCEPT)])
        self.assertEqual(result["batch"]["source"], "front_check")
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(result["front"]["limits"], REFRESH_LIMITS)
        self.assertFalse(result["front"]["resume_required"])
        self.assertEqual(result["front"]["summary"]["assets"], 2)
        self.assertEqual(result["front"]["summary"]["asset_observations"], 2)
        entry = result["front"]["observations"][0]
        self.assertEqual(entry["triage"]["state"], "needs_review")
        self.assertEqual({finding["code"] for finding in entry["findings"]}, {"asset_http_error", "asset_html_instead_of_code"})
        self.assertTrue(all(finding["observed_at"] for finding in entry["findings"]))
        observations = self.store.rows("SELECT o.* FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (check,))
        self.assertEqual(len(observations), 1)
        self.assertEqual(self.store.rows("SELECT * FROM claims"), old_claims)
        for row in self.store.rows("SELECT facts_json FROM front_assets"):
            facts = json.loads(row["facts_json"])
            self.assertNotIn("text", facts)
            self.assertIn(facts["request_accept"], {CSS_ACCEPT, SCRIPT_ACCEPT})
        before = self.store.rows("SELECT * FROM front_assets ORDER BY id")
        self.run_fixture(check, FakeCollector({}))
        self.assertEqual(before, self.store.rows("SELECT * FROM front_assets ORDER BY id"))

    def test_pause_resume_and_interrupted_asset_do_not_repeat_finished_html_or_css(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        first = FakeCollector(self.pages_with_assets())
        result = self.run_fixture(check, first, stop_after=1)
        self.assertEqual(first.calls, [CLIENT])
        self.assertEqual(result["batch"]["state"], "paused")
        self.assertEqual(result["front"]["summary"]["asset_pending"], 2)
        second = FakeCollector(self.pages_with_assets())
        self.run_fixture(check, second, stop_after=1)
        self.assertEqual(second.calls, [CLIENT + "main.css"])
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_fixture(check, interrupt)
        self.assertEqual(self.store.batch(check)["state"], "interrupted")
        self.store.close()
        self.store = Store(self.path)
        resumed = FakeCollector(self.pages_with_assets())
        result = self.run_fixture(check, resumed)
        self.assertEqual(resumed.calls, [CLIENT + "app.js"])
        self.assertEqual(result["batch"]["state"], "complete")
        attempts = self.store.one("SELECT attempts FROM tasks WHERE batch_id=? AND url=?", (check, CLIENT + "app.js"))
        self.assertEqual(attempts["attempts"], 2)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_refresh_runner_never_processes_front_asset_tasks_as_html(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector(self.pages_with_assets()), stop_after=1)
        run_refresh(self.store, check, collector=FakeCollector({}), progress=lambda _: None)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (check,))["n"], 1)
        self.assertEqual(front_report(self.store, check)["summary"]["asset_pending"], 2)

    def test_recent_asset_refusal_retains_original_date_across_new_check(self):
        parent, sites = self.parent()
        first = self.check(parent, sites)
        pages = self.pages_with_assets()
        refused_date = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        pages[CLIENT + "main.css"].update(status=403, error="Refus HTTP 403", fetched_at=refused_date)
        self.run_fixture(first, FakeCollector(pages))
        second = self.check(first, sites)
        collector = FakeCollector({CLIENT: pages[CLIENT], CLIENT + "app.js": pages[CLIENT + "app.js"]})
        result = self.run_fixture(second, collector)
        self.assertEqual(collector.calls, [CLIENT, CLIENT + "app.js"])
        asset = next(row for row in result["front"]["observations"][0]["assets"] if row["kind"] == "stylesheet")
        self.assertEqual(asset["observed_at"], refused_date)
        self.assertIsNotNone(asset["facts"]["reused_asset_id"])
        self.assertEqual(asset["result"]["triage"]["state"], "unknown")
        self.assertEqual(asset["result"]["findings"], [])

    def test_robots_transport_partial_and_challenge_assets_stay_unknown(self):
        parent, sites = self.parent()
        for changes in ({"error": "robots.txt illisible"}, {"error": "DNS resolution failed", "status": None},
                        {"truncated": True}, {"external_redirect": "https://external.example/"},
                        {"status": 200, "content_type": "text/html", "text": "<title>Just a moment...</title>"}):
            with self.subTest(changes=changes):
                check = self.check(parent, sites)
                pages = self.pages_with_assets()
                pages[CLIENT + "main.css"].update(changes)
                # Fresh synthetic domain for this check avoids intentional refusal reuse.
                with patch("wp_public_triage.front._recent_asset_refusal", return_value=None):
                    result = self.run_fixture(check, FakeCollector(pages))
                entry = result["front"]["observations"][0]
                self.assertEqual(entry["triage"]["state"], "unknown")
                self.assertEqual(entry["findings"], [])

    def test_network_budget_is_shared_with_html_and_persistent_on_resume(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.config(check, max_gets=1)
        pages, calls = self.pages_with_assets(), []
        def collector(url, *, before_request, **options):
            self.assertLessEqual(options["seconds"], 30)
            self.assertEqual(options["max_requests"], 1)
            before_request(url)
            calls.append(url)
            return deepcopy(pages[url])
        result = self.run_fixture(check, collector)
        self.assertEqual(calls, [CLIENT])
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(result["http_attempts"], 1)
        result = self.run_fixture(check, FakeCollector({}))
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(result["http_attempts"], 1)

    def test_assets_reserve_before_attempt_and_interruption_does_not_refund(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector(self.pages_with_assets()), stop_after=1)
        self.config(check, max_gets=1)
        calls = []
        def collector(url, *, before_request, **options):
            before_request(url)
            calls.append(url)
            before_request(url + "second")
            raise AssertionError("Second GET cannot be reserved")
        result = self.run_fixture(check, collector)
        self.assertEqual(calls, [CLIENT + "main.css"])
        self.assertEqual(result["http_attempts"], 1)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(front_report(self.store, check)["summary"]["asset_observations"], 0)
        self.assertEqual(self.run_fixture(check, FakeCollector({}))["http_attempts"], 1)

    def test_elapsed_and_config_bounds_are_preserved(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector(self.pages_with_assets()), stop_after=1)
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET elapsed_seconds=180 WHERE id=?", (check,))
        result = self.run_fixture(check, FakeCollector({}))
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertGreaterEqual(result["batch"]["elapsed_seconds"], 180)
        self.assertEqual(result["http_attempts"], 0)
        self.config(check, max_gets=61)
        with self.assertRaises(ValueError):
            self.run_fixture(check, FakeCollector({}))
        for selection in ([], [True], [0], ["https://arbitrary.example/"], sites * 11):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                self.check(parent, selection)
        with self.assertRaises(ValueError):
            self.run_fixture(parent, FakeCollector({}))

    def test_expired_parent_html_never_restarts_pending_asset_requests(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector(self.pages_with_assets()), stop_after=1)
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00' WHERE task_id IN (SELECT id FROM tasks WHERE batch_id=?)", (check,))
        collector = FakeCollector({})
        result = self.run_fixture(check, collector)
        self.assertEqual(collector.calls, [])
        self.assertEqual(result["front"]["summary"]["asset_observations"], 0)
        self.assertEqual(result["front"]["observations"][0]["triage"]["state"], "unknown")
        self.assertFalse(result["front"]["resume_required"])

    def test_two_interrupted_attempts_are_terminal_without_a_third_request(self):
        parent, sites = self.parent()
        check = self.check(parent, sites)
        self.run_fixture(check, FakeCollector(self.pages_with_assets()), stop_after=1)
        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt
        for _ in range(2):
            with self.assertRaises(KeyboardInterrupt):
                self.run_fixture(check, interrupted)
        collector = FakeCollector(self.pages_with_assets())
        result = self.run_fixture(check, collector)
        self.assertEqual(collector.calls, [CLIENT + "app.js"])
        self.assertEqual(result["front"]["observations"][0]["triage"]["state"], "unknown")
        self.assertEqual(result["front"]["summary"]["asset_observations"], 1)
        css = next(asset for asset in result["front"]["observations"][0]["assets"] if asset["kind"] == "stylesheet")
        self.assertEqual(css["attempts"], 2)
        self.assertIsNone(css["observed_at"])
        self.assertEqual(css["result"]["findings"], [])

    def test_unselected_observation_never_borrows_a_front_result(self):
        parent, _ = self.parent()
        analyze_front_batch(self.store, parent)
        state = attach_front(self.store, {"sites": [{"site": site_key(CLIENT), "observation_id": None},
                                                   {"site": site_key(CLIENT)}]})
        for site in state["sites"]:
            self.assertEqual(site["front"]["triage"]["state"], "not_analyzed")
            self.assertIsNone(site["front"]["observation_id"])
            self.assertIsNone(site["front"]["analysis_id"])
            self.assertEqual(site["front"]["findings"], [])
            self.assertEqual(len(site["front_observations"]), 1)


if __name__ == "__main__":
    unittest.main()
