"""The campaign list reports only what the selected campaign has observed."""

from pathlib import Path
import tempfile
import unittest

from wp_public_triage.management import _save, create_campaign, enqueue_existing_campaign, job_action, list_campaigns
from wp_public_triage.management_worker import _new_campaign
from wp_public_triage.paths import VERSION as PATH_ANALYSIS_VERSION
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store, dumps


BEFORE = "2026-11-30T00:00:00+00:00"
AFTER = "2026-12-01T00:00:00+00:00"


class CampaignTrackingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)

    def campaign(self):
        return create_campaign(self.store, {"name": "Campagne fixture", "channel": "agency", "cities": ["Lyon"]})

    def manifest(self, key, value):
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", (key, dumps(value)))

    def path_batch(self):
        return self.store.create_batch(configuration(), source="path_check")

    def path_task(self, batch, suffix, *, at=None, status=None, error=None, analysis=False):
        url = "https://paths.example/" + suffix
        with self.store.transaction():
            agency = self.store.agency("https://paths.example/", "Fixture")
            task = self.store.enqueue(batch, agency, url, "site_page")
            if at:
                self.store.db.execute("UPDATE tasks SET state=?,error=? WHERE id=?",
                                      ("done" if status == 200 else "blocked", error, task))
                page = {"status": status, "text": "Corps privé de la fixture", "error": error}
                observed = self.store.db.execute("""INSERT INTO observations
                    (task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)""",
                    (task, at, dumps(page), "{}", AFTER)).lastrowid
                if analysis:
                    self.store.db.execute("""INSERT INTO path_analyses(observation_id,analyzer_version,analyzed_at,result_json)
                        VALUES (?,?,?,?)""", (observed, PATH_ANALYSIS_VERSION, at,
                        dumps({"technical": {"public_state": {"status": status}}})))
        return task

    def saved_campaign(self, ident):
        with Store(self.path, readonly=True) as read:
            return next(c for c in list_campaigns(read)["campaigns"] if c["id"] == ident)

    def test_queued_campaign_shows_unknown_counts_before_its_first_turn(self):
        job = self.campaign()
        listed = self.saved_campaign(None)
        self.assertEqual(listed["job_id"], job["id"])
        self.assertEqual(listed["job_state"], "queued")
        self.assertIsNone(listed["tracking"]["discovery_results"])
        self.assertIsNone(listed["tracking"]["discovery_unique_hosts"])
        self.assertIsNone(listed["tracking"]["selected_sites"])
        self.assertIsNone(listed["tracking"]["pages_checked"])

    def test_path_counts_use_latest_observation_per_url_across_continuations(self):
        job = self.campaign()
        campaign_id = _new_campaign(self.store, job)
        source = self.store.one("SELECT id FROM batches WHERE source='dataforseo'")["id"]
        old, current, outside = self.path_batch(), self.path_batch(), self.path_batch()
        with self.store.transaction():
            self.store.add_discovery(source, "dataforseo", "query", {"url": "https://source.example/"})
            self.store.add_discovery(outside, "dataforseo", "query", {"url": "https://elsewhere.example/"})
        self.manifest("anomaly_campaign:owned", {"groups": [{"batch_id": current, "batch_history": [old, old]}]})
        self.path_task(current, "repeated", at=AFTER, error="Échec du collecteur (OperationalError)", analysis=True)
        self.path_task(old, "repeated", at=BEFORE, status=200, analysis=True)
        self.path_task(old, "old-reply", at=BEFORE, status=200, analysis=True)
        self.path_task(old, "old-pending")
        self.path_task(current, "current-reply", at=AFTER, status=503)
        self.path_task(current, "current-pending")
        self.path_task(outside, "unrelated-reply", at=AFTER, status=200)
        with self.store.transaction():
            _save(self.store, {**job, "campaign_id": campaign_id, "phase": "checking_paths", "path_site_ids": [1, 2, 1],
                               "path_campaigns": [{"id": "owned"}], "last_activity_at": BEFORE, "finished_at": AFTER})
        tracking = self.saved_campaign(campaign_id)["tracking"]
        self.assertEqual(tracking, {"phase": "checking_paths", "finished_at": AFTER, "last_activity_at": BEFORE,
            "next_at": None, "selected_sites": 2, "discovery_results": 1,
            "discovery_unique_hosts": 1, "discovery_repeated_host_results": 0, "discovery_unusable_results": 0,
            "pages_checked": 2, "pages_unobserved": 1, "pages_local_error": 1, "pages_pending": 1})

    def test_historical_research_uses_its_active_wrapper_and_priority_path(self):
        key = "research:fixture"
        batch = self.path_batch()
        self.path_task(batch, "researched", at=AFTER, status=200, analysis=True)
        self.manifest(key, {"steps": [], "priority_queue": [{"kind": "public_paths", "id": batch}],
                            "worker": {"phase": "checking_paths"}, "last_inventory": {"count": 1000}})
        old = enqueue_existing_campaign(self.store, key)
        job_action(self.store, old["id"], "cancel")
        current = enqueue_existing_campaign(self.store, key)
        with self.store.transaction():
            _save(self.store, {**old, "state": "cancelled", "created_at": BEFORE})
            _save(self.store, {**current, "state": "waiting", "created_at": AFTER, "not_before": AFTER})
        listed = self.saved_campaign(key)
        self.assertEqual(listed["job_id"], current["id"])
        self.assertEqual(listed["job_state"], "waiting")
        self.assertEqual(listed["tracking"]["phase"], "checking_paths")
        self.assertEqual(listed["tracking"]["next_at"], AFTER)
        self.assertEqual(listed["tracking"]["pages_checked"], 1)
        self.assertIsNone(listed["tracking"]["selected_sites"])
        self.assertIsNone(listed["tracking"]["discovery_results"])

    def test_explicit_manifest_owner_takes_precedence_over_a_legacy_wrapper(self):
        owner = self.campaign()
        campaign_id = _new_campaign(self.store, owner)
        wrapper = enqueue_existing_campaign(self.store, campaign_id)
        self.assertNotEqual(wrapper["id"], owner["id"])
        self.assertEqual(self.saved_campaign(campaign_id)["job_id"], owner["id"])

    def test_zero_discoveries_requires_a_finished_source_response(self):
        job = self.campaign()
        campaign_id = _new_campaign(self.store, job)
        source = self.store.one("SELECT id FROM batches WHERE source='dataforseo'")["id"]
        with self.store.transaction():
            self.store.db.execute("""INSERT INTO api_calls(batch_id,operation,query,created_at,state,reserved_microusd,result_json)
                VALUES (?,?,?,?,?,?,?)""", (source, "search_submit", "query", BEFORE, "done", 0, "{}"))
        self.assertIsNone(self.saved_campaign(campaign_id)["tracking"]["discovery_results"])
        with self.store.transaction():
            self.store.db.execute("""INSERT INTO api_calls(batch_id,operation,query,created_at,state,reserved_microusd,result_json)
                VALUES (?,?,?,?,?,?,?)""", (source, "search_result", "receipt", AFTER, "done", 0, dumps({"state": "done"})))
        self.assertEqual(self.saved_campaign(campaign_id)["tracking"]["discovery_results"], 0)
        self.assertEqual(self.saved_campaign(campaign_id)["tracking"]["discovery_unique_hosts"], 0)

    def test_ordinary_discovery_aggregates_hosts_without_conflating_urls_or_other_batches(self):
        job = self.campaign()
        campaign_id = _new_campaign(self.store, job)
        source = self.store.one("SELECT id FROM batches WHERE source='dataforseo'")["id"]
        outside = self.store.create_batch(configuration(), source="dataforseo")
        with self.store.transaction():
            for query, url in [("q1", "https://www.one.example/"), ("q1", "http://one.example/project/"),
                               ("q2", "https://www.one.example/"), ("q2", "https://two.example/"),
                               ("q2", "not a URL")]:
                self.store.add_discovery(source, "dataforseo", query, {"url": url})
            self.store.add_discovery(outside, "dataforseo", "q", {"url": "https://outside.example/"})
        tracking = self.saved_campaign(campaign_id)["tracking"]
        self.assertEqual(tracking["discovery_results"], 5)
        self.assertEqual(tracking["discovery_unique_hosts"], 2)
        self.assertEqual(tracking["discovery_repeated_host_results"], 2)
        self.assertEqual(tracking["discovery_unusable_results"], 1)
        self.assertNotIn("one.example", dumps(tracking))
