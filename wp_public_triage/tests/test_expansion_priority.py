"""Compare retrieved business sources early, retaining the original scopes."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wp_public_triage.corpus_expansion import (
    _child, _execution_indices, _save, create_plan,
    prioritize_retrieved_business_steps, report, run_plan,
)
from wp_public_triage.storage import Store


class ExpansionPriorityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = Store(Path(self.temporary.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        network.start()
        self.addCleanup(network.stop)
        self.plan_id = create_plan(self.store, [
            {"kind": "search", "cities": ["Paris"]},
            {"kind": "grow", "from_step": 0},
            {"kind": "business", "city": "Albi", "activity": "traiteur"},
        ])
        self.calls = []

    def prepare_business(self, *, retrieved=True):
        plan = report(self.store, self.plan_id)
        child = _child(self.store, plan, 2)
        if retrieved:
            call, _ = self.store.reserve_api(child, "search_result", "fixture-task", "0")
            self.store.finish_api(call["id"], result={"state": "done", "items": [], "cost_usd": "0"})
        return child

    def amend(self):
        return prioritize_retrieved_business_steps(self.store, self.plan_id, [2], reason="Compare sources")

    def finish(self, kind):
        def complete(store, batch_id, *args, **kwargs):
            self.calls.append((kind, batch_id))
            with store.transaction():
                if kind == "search":
                    store.add_discovery(batch_id, "import", "fixture", {
                        "url": "https://agency.example/", "title": "Agence WordPress"})
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch_id,))
        return complete

    def execute(self, **kwargs):
        with patch("wp_public_triage.corpus_expansion.run_business", side_effect=self.finish("business")), \
                patch("wp_public_triage.corpus_expansion.run_campaign", side_effect=self.finish("search")), \
                patch("wp_public_triage.corpus_expansion.run_growth", side_effect=self.finish("grow")):
            return run_plan(self.store, self.plan_id, client=object(), progress=lambda _: None, **kwargs)

    def test_default_plan_retains_historical_dependency_order(self):
        result = self.execute()
        self.assertEqual([kind for kind, _ in self.calls], ["search", "grow", "business"])
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["steps"][1]["from_step"], 0)

    def test_retrieved_sample_runs_first_then_resumes_original_children_and_limits(self):
        child = self.prepare_business()
        config = copy.deepcopy(self.store.batch(child)["config"])
        ledger = self.store.rows("SELECT * FROM api_calls ORDER BY id")
        amended = self.amend()
        self.assertEqual(amended, self.amend())
        first = self.execute(stop_after_steps=1)
        self.assertEqual(first["state"], "paused")
        self.assertEqual(first["current_step"], 2)
        self.assertEqual(first["steps"][0]["state"], "pending")
        self.assertEqual(first["steps"][1]["from_step"], 0)
        self.assertIsNone(first["steps"][0]["batch_id"])
        final = self.execute()
        self.assertEqual([kind for kind, _ in self.calls], ["business", "search", "grow"])
        self.assertEqual(final["state"], "complete")
        self.assertEqual(final["steps"][2]["batch_id"], child)
        self.assertEqual(self.store.batch(child)["config"], config)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls ORDER BY id"), ledger)

    def test_invalid_priority_is_rejected_without_manifest_or_batch_changes(self):
        self.prepare_business()
        before = report(self.store, self.plan_id)
        count = self.store.one("SELECT COUNT(*) n FROM batches")["n"]
        for indices in ([], [True], [-1], [3], [0], [1], [2, 2], None):
            with self.subTest(indices=indices), self.assertRaises(ValueError):
                prioritize_retrieved_business_steps(self.store, self.plan_id, indices, reason="Fixture")
        self.assertEqual(report(self.store, self.plan_id), before)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], count)

    def test_unprepared_or_unretrieved_business_does_not_create_or_pay_for_work(self):
        before = report(self.store, self.plan_id)
        with self.assertRaises(ValueError):
            self.amend()
        self.assertEqual(report(self.store, self.plan_id), before)
        self.prepare_business(retrieved=False)
        before = report(self.store, self.plan_id)
        with self.assertRaises(ValueError):
            self.amend()
        self.assertEqual(report(self.store, self.plan_id), before)
        self.assertEqual(self.store.api_totals()["calls"], 0)

    def test_incompatible_business_scope_is_not_adopted(self):
        self.prepare_business()
        plan = report(self.store, self.plan_id)
        plan["steps"][2]["activity"] = "camping"
        with self.store.transaction():
            _save(self.store, plan)
        with self.assertRaises(ValueError):
            self.amend()
        self.assertNotIn("execution_priority", report(self.store, self.plan_id))

    def test_interrupted_business_reuses_its_batch_and_priority_on_resume(self):
        child = self.prepare_business()
        self.amend()
        with patch("wp_public_triage.corpus_expansion.run_business", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            run_plan(self.store, self.plan_id, client=object(), progress=lambda _: None)
        interrupted = report(self.store, self.plan_id)
        self.assertEqual(interrupted["state"], "interrupted")
        self.assertEqual(interrupted["current_step"], 2)
        self.execute(stop_after_steps=1)
        self.assertEqual(self.calls, [("business", child)])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 1)

    def test_existing_provider_failure_still_stops_without_another_call(self):
        child = self.prepare_business()
        self.amend()
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='provider_error' WHERE id=?", (child,))
        before = self.store.api_totals()
        result = self.execute()
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.api_totals(), before)

    def test_malformed_saved_policy_cannot_start_collection(self):
        plan = report(self.store, self.plan_id)
        plan["execution_priority"] = {"policy": "unknown", "business_step_indices": [2]}
        with self.store.transaction():
            _save(self.store, plan)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"], 0)


if __name__ == "__main__":
    unittest.main()
