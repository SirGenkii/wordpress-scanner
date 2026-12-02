"""Aggregate snapshots preserve real dated counts and never reconstruct history."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.inventory_history import (
    KEY, inventory_history, record_inventory_snapshot,
)
from wp_public_triage.research_runner import update_reports
from wp_public_triage.storage import Store, dumps


class InventoryHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "corpus.sqlite3"
        self.store = Store(self.db)
        self.addCleanup(self.store.close)
        self.clock = datetime(2026, 11, 29, tzinfo=timezone.utc)

    def date(self, hour):
        return (self.clock + timedelta(hours=hour)).isoformat()

    def summary(self, value):
        return {"eligible_wordpress_sites": value, "checked_wordpress_sites_total": value - 1,
                "checked_wordpress_sites": value - 2, "checked_wordpress_sites_stale": 1,
                "never_checked_wordpress_sites": 1, "unchecked_wordpress_sites": 2,
                "corpus_sites_total": value + 1, "count": 0, "stale_anomaly_sites": 0,
                "max_age_hours": 48}

    def save(self, key, value):
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) "
                                  "DO UPDATE SET value=excluded.value", (key, dumps(value)))

    def snapshot(self, hour, value):
        return {"generated_at": self.date(hour), "summary": self.summary(value)}

    def test_empty_and_invalid_limit(self):
        self.assertEqual(inventory_history(self.store)["points"], [])
        self.assertFalse(inventory_history(self.store)["available"])
        for invalid in (0, -1, True, 501, "20"):
            with self.assertRaises(ValueError):
                inventory_history(self.store, limit=invalid)
        self.assertIsNone(self.store.one("SELECT key FROM metadata WHERE key=?", (KEY,)))

    def test_legacy_fallback_is_dated_sanitized_and_read_only(self):
        self.save("research:fixture", {
            "last_inventory_at": self.date(2),
            "last_inventory": {"eligible_wordpress_sites": 4, "checked_wordpress_sites": 3,
                               "count": 0, "checked_wordpress_sites_total": True,
                               "sites": ["not-exported.example"]}})
        self.save("management_job:fixture", {
            "last_checkpoint_at": self.date(3),
            "result": {"inventory_summary": {"eligible_wordpress_sites": 5, "count": 1},
                       "private": "not-exported"}})
        self.save("management_job:undated", {"result": {"inventory_summary": {"count": 100}}})
        self.save("managed_inventory", self.snapshot(4, 6))
        before = self.store.rows("SELECT key,value FROM metadata ORDER BY key")
        with Store(self.db, readonly=True) as reader:
            result = inventory_history(reader)
        self.assertEqual([p["source"] for p in result["points"]], ["research", "job", "managed"])
        self.assertEqual(result["points"][1]["date_basis"], "last_checkpoint_at")
        self.assertEqual(result["points"][0]["summary"]["count"], 0)
        self.assertIsNone(result["points"][0]["summary"]["checked_wordpress_sites_total"])
        self.assertIsNone(result["points"][0]["summary"]["max_age_hours"])
        self.assertEqual(result["points"][-1]["summary"]["corpus_sites_total"], 7)
        self.assertNotIn("not-exported", dumps(result))
        self.assertEqual(before, self.store.rows("SELECT key,value FROM metadata ORDER BY key"))

    def test_checkpoint_preserves_legacy_then_deduplicates_retry(self):
        self.save("managed_inventory", self.snapshot(2, 4))
        with self.store.transaction():
            record_inventory_snapshot(self.store, self.snapshot(3, 5))
            self.save("managed_inventory", self.snapshot(3, 5))
        stored = self.store.one("SELECT value FROM metadata WHERE key=?", (KEY,))["value"]
        record_inventory_snapshot(self.store, self.snapshot(3, 5))
        self.assertEqual(stored, self.store.one("SELECT value FROM metadata WHERE key=?", (KEY,))["value"])
        result = inventory_history(self.store)
        self.assertEqual(result["total"], 2)
        self.assertEqual([p["source"] for p in result["points"]], ["managed", "checkpoint"])
        self.assertEqual([p["summary"]["eligible_wordpress_sites"] for p in result["points"]], [4, 5])

    def test_same_instant_prefers_report_without_combining_different_summaries(self):
        self.save("management_job:fixture", {
            "last_checkpoint_at": "2026-11-29T01:00:00+01:00",
            "result": {"inventory_summary": {"eligible_wordpress_sites": 99, "checked_wordpress_sites_total": 98}}})
        self.save("managed_inventory", {
            "generated_at": self.date(0),
            "summary": {"eligible_wordpress_sites": 3, "checked_wordpress_sites": 2}})
        result = inventory_history(self.store)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["points"][0]["summary"]["eligible_wordpress_sites"], 3)
        self.assertIsNone(result["points"][0]["summary"]["checked_wordpress_sites_total"])

    def test_bounded_retention_and_compact_projection_keep_real_endpoints(self):
        with patch("wp_public_triage.inventory_history.MAX_RETAINED_POINTS", 8):
            for hour in range(14):
                record_inventory_snapshot(self.store, self.snapshot(hour, 2 + hour))
        retained = json.loads(self.store.one("SELECT value FROM metadata WHERE key=?", (KEY,))["value"])
        self.assertLessEqual(len(retained["points"]), 8)
        self.assertTrue(retained["compacted"])
        result = inventory_history(self.store, limit=3)
        self.assertTrue(result["sampled"])
        self.assertEqual(len(result["points"]), 3)
        self.assertEqual(result["points"][0]["summary"]["eligible_wordpress_sites"], 2)
        self.assertEqual(result["points"][-1]["summary"]["eligible_wordpress_sites"], 15)
        self.assertEqual(inventory_history(self.store, limit=1)["points"], result["points"][-1:])
        for point in result["points"]:
            self.assertIn(point, retained["points"])

    def test_publication_records_and_retains_previous_snapshot_atomically(self):
        previous = self.snapshot(2, 4)
        self.save("managed_inventory", previous)
        next_report = self.snapshot(3, 5)
        with patch("wp_public_triage.research_runner.prepare_cached_qualifications", return_value=None), \
                patch("wp_public_triage.research_runner.wordpress_anomaly_report", return_value=next_report), \
                patch("wp_public_triage.research_runner.export_anomaly_report"), \
                patch("wp_public_triage.research_runner.context_from_store"), \
                patch("wp_public_triage.research_runner.export_repair_report",
                      return_value={"presentation": {"groups": []}}):
            update_reports(self.store)
        self.assertEqual(json.loads(self.store.one("SELECT value FROM metadata WHERE key='managed_inventory'")["value"]),
                         next_report)
        self.assertEqual([p["summary"]["eligible_wordpress_sites"] for p in inventory_history(self.store)["points"]], [4, 5])


if __name__ == "__main__":
    unittest.main()
