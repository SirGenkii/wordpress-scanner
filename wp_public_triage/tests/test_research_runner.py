"""The deployable worker resumes manifests without operational Python scripts."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.provider_settings import OperatorLimitDeferred
from wp_public_triage.research_runner import _followup, run_checkpoint
from wp_public_triage.storage import Store, dumps, now


class ResearchRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "corpus.sqlite3")
        self.addCleanup(self.store.close)
        self.key = "research:fixture"
        self.plan = {"id": "fixture", "state": "running", "created_at": now(), "steps": [],
                     "priority_queue": [{"kind": "paths", "id": "a" * 12, "state": "pending", "site_ids": [1]}],
                     "large_wave_scheduling": {"foreground_children_per_expansion": 2, "foreground_since_expansion": 0}}
        self.inventory = {"generated_at": now(), "summary": {"count": 0}, "sites": [],
                          "unchecked_wordpress_site_ids": [], "eligible_wordpress_site_ids": [], "repair_groups": []}
        self.save(self.plan)

    def save(self, plan):
        with self.store.transaction():
            self.store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (self.key, dumps(plan)))

    def read(self):
        return json.loads(self.store.one("SELECT value FROM metadata WHERE key=?", (self.key,))["value"])

    def execute(self, result):
        with patch("wp_public_triage.research_runner.run_anomaly_campaign", return_value=result) as child, \
                patch("wp_public_triage.research_runner.update_reports", return_value=self.inventory), \
                patch("wp_public_triage.research_runner.candidate_selection", return_value={"selections": []}):
            value = run_checkpoint(self.store, self.key, client_factory=lambda _: self.fail("Free controls need no provider"), progress=lambda _: None)
        return value, child

    def test_one_checkpoint_keeps_original_child_and_scheduling_position_without_credentials(self):
        before = copy.deepcopy(self.plan["priority_queue"])
        value, child = self.execute({"state": "paused", "global": self.inventory})
        self.assertEqual(value["state"], "paused")
        child.assert_called_once()
        after = self.read()
        self.assertEqual(after["current"], {"kind": "paths", "id": "a" * 12})
        self.assertEqual(after["priority_queue"][0]["id"], before[0]["id"])
        self.assertEqual(after["priority_queue"][0]["site_ids"], before[0]["site_ids"])
        self.assertEqual(after["large_wave_scheduling"]["foreground_since_expansion"], 1)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_resume_finishes_same_child_then_publishes_confirmed_end(self):
        self.execute({"state": "paused", "global": self.inventory})
        self.execute({"state": "complete", "global": self.inventory})
        value, child = self.execute({"state": "complete", "global": self.inventory})
        self.assertEqual(value["state"], "complete")
        child.assert_not_called()
        self.assertIsNotNone(self.read()["finished_at"])
        before = self.read()
        self.assertEqual(run_checkpoint(self.store, self.key)["state"], "complete")
        self.assertEqual(before, self.read())

    def test_daily_limit_preserves_child_and_waits_instead_of_declaring_it_limited(self):
        deferred = OperatorLimitDeferred("Limite quotidienne")
        with patch("wp_public_triage.research_runner.run_anomaly_campaign", side_effect=deferred), self.assertRaises(OperatorLimitDeferred):
            run_checkpoint(self.store, self.key)
        value = self.read()
        self.assertEqual(value["state"], "waiting")
        self.assertEqual(value["not_before"], deferred.not_before)
        self.assertEqual(value["priority_queue"][0]["state"], "pending")
        self.assertEqual(value["priority_queue"][0]["id"], "a" * 12)

    def test_unknown_step_cannot_execute_manifest_text(self):
        self.plan["priority_queue"][0]["id"] = "$(untrusted)"
        self.save(self.plan)
        with self.assertRaises(ValueError):
            run_checkpoint(self.store, self.key)
        self.assertEqual(self.read()["state"], "error")
        with self.assertRaises(ValueError):
            run_checkpoint(self.store, "research:../../outside")

    def test_followup_child_and_parent_link_commit_together_when_next_creation_fails(self):
        plan = {**self.plan, "worker": {"phase": "publishing_reports"}, "priority_queue": []}
        self.save(plan)
        inventory = {**self.inventory, "unchecked_wordpress_site_ids": list(range(1, 202))}
        created = []
        def create(store, selected, **kwargs):
            identifier = (str(len(created) + 1) * 12)
            store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", ("fixture_child:" + identifier, dumps(selected)))
            created.append(identifier)
            if len(created) == 2:
                raise RuntimeError("Interruption pendant la deuxième création")
            return identifier
        with patch("wp_public_triage.research_runner.create_anomaly_campaign", side_effect=create), self.assertRaises(RuntimeError):
            _followup(self.store, self.key, plan, inventory)
        stored = self.read()
        self.assertEqual([step["id"] for step in stored["priority_queue"]], [created[0]])
        self.assertIsNotNone(self.store.one("SELECT key FROM metadata WHERE key=?", ("fixture_child:" + created[0],)))
        self.assertIsNone(self.store.one("SELECT key FROM metadata WHERE key=?", ("fixture_child:" + created[1],)))
        self.assertEqual(plan["priority_queue"], stored["priority_queue"])

    def test_signal_after_followup_commit_does_not_erase_its_durable_link(self):
        def committed_then_interrupt(store, key, plan, inventory):
            retained = self.read()
            retained["priority_queue"].append({"kind": "paths", "id": "b" * 12, "state": "pending", "site_ids": [2]})
            self.save(retained)
            raise KeyboardInterrupt
        with patch("wp_public_triage.research_runner.run_anomaly_campaign", return_value={"state": "complete"}), \
                patch("wp_public_triage.research_runner.update_reports", return_value=self.inventory), \
                patch("wp_public_triage.research_runner._followup", side_effect=committed_then_interrupt), self.assertRaises(KeyboardInterrupt):
            run_checkpoint(self.store, self.key)
        retained = self.read()
        self.assertEqual(retained["state"], "interrupted")
        self.assertEqual(retained["priority_queue"][-1]["id"], "b" * 12)

    def test_higher_page_ceiling_does_not_deepen_automatic_discovery_followups(self):
        from wp_public_triage.provider_settings import set_limits
        set_limits(self.store, {"max_pages_per_site": 20})
        plan = {**self.plan, "priority_queue": []}
        self.save(plan)
        inventory = {**self.inventory, "unchecked_wordpress_site_ids": [123]}
        with patch("wp_public_triage.research_runner.create_anomaly_campaign", return_value="b" * 12) as create, \
                patch("wp_public_triage.research_runner.candidate_selection", return_value={"selections": []}):
            _followup(self.store, self.key, plan, inventory)
        self.assertEqual(create.call_args.kwargs["pages_per_site"], 5)
        self.assertEqual(self.store.api_totals()["calls"], 0)


if __name__ == "__main__":
    unittest.main()
