import copy
from datetime import datetime, timezone
import json
import unittest

from wp_public_triage.research_scheduling import record_research_step, select_research_step


NOW = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
FUTURE = "2026-11-30T00:00:00+00:00"


def step(kind, ident, state="pending", **extra):
    return {"kind": kind, "id": ident, "state": state, **extra}


def plan(*, priority=(), steps=(), amended=True, count=0, last=None):
    result = {"steps": list(steps), "priority_queue": list(priority)}
    if amended:
        result["large_wave_scheduling"] = {
            "foreground_children_per_expansion": 2,
            "foreground_since_expansion": count,
            "last_expansion_id": last,
        }
    return result


class ResearchSchedulingTests(unittest.TestCase):
    def test_legacy_foreground_order_and_identity_are_unchanged(self):
        candidate = step("candidates", "candidate")
        control = step("paths", "control")
        p = plan(priority=[candidate, control], steps=[step("expansion", "region")], amended=False)
        before = copy.deepcopy(p)
        self.assertIs(select_research_step(p, NOW), control)
        record_research_step(p, control)
        self.assertEqual(p, before)

    def test_legacy_expansion_precedes_background_and_historical_jobs(self):
        expansion = step("expansion", "region", not_before=FUTURE)
        p = plan(priority=[step("paths", "later", not_before=FUTURE),
                           step("paths", "background", background=True)],
                 steps=[step("paths", "historical"), expansion], amended=False)
        # The old driver did not apply not_before to its main expansion steps.
        self.assertIs(select_research_step(p, NOW), expansion)

    def test_legacy_background_then_historical_then_finished(self):
        background = step("paths", "background", background=True)
        historical = step("paths", "historical")
        p = plan(priority=[background], steps=[historical], amended=False)
        self.assertIs(select_research_step(p, NOW), background)
        background["state"] = "limited"
        self.assertIs(select_research_step(p, NOW), historical)
        historical["state"] = "complete"
        self.assertIsNone(select_research_step(p, NOW))

    def test_urgent_public_paths_preempt_a_discovery_turn(self):
        urgent = step("public_paths", "repair")
        p = plan(priority=[step("paths", "control"), urgent],
                 steps=[step("expansion", "region")], count=2)
        self.assertIs(select_research_step(p, NOW), urgent)
        before = copy.deepcopy(p["large_wave_scheduling"])
        record_research_step(p, urgent)
        self.assertEqual(p["large_wave_scheduling"], before)
        urgent["state"] = "complete"
        self.assertEqual(select_research_step(p, NOW)["id"], "region")

    def test_two_bounded_foreground_children_then_one_expansion(self):
        control = step("paths", "control", state="paused")
        expansion = step("expansion", "region", state="paused")
        p = plan(priority=[control], steps=[expansion])
        selected = []
        for _ in range(6):
            chosen = select_research_step(p, NOW)
            selected.append(chosen["id"])
            record_research_step(p, chosen)
        self.assertEqual(selected, ["control", "control", "region", "control", "control", "region"])
        self.assertEqual(p["large_wave_scheduling"]["foreground_since_expansion"], 0)

    def test_round_robin_discovery_preserves_each_plan_step(self):
        expansions = [step("expansion", name, current_step=i) for i, name in enumerate("abc")]
        p = plan(steps=expansions)
        before = copy.deepcopy(expansions)
        selected = []
        for _ in range(5):
            chosen = select_research_step(p, NOW)
            selected.append(chosen["id"])
            record_research_step(p, chosen)
        self.assertEqual(selected, ["a", "b", "c", "a", "b"])
        self.assertEqual(expansions, before)

    def test_round_robin_uses_a_finished_last_plan_as_its_position(self):
        expansions = [step("expansion", "a"), step("expansion", "b", "complete"), step("expansion", "c")]
        p = plan(steps=expansions, last="b")
        self.assertIs(select_research_step(p, NOW), expansions[2])

    def test_round_robin_skips_deferred_and_background_plans(self):
        expansions = [step("expansion", "a", not_before=FUTURE),
                      step("expansion", "b", background=True), step("expansion", "c")]
        p = plan(steps=expansions, last="missing")
        self.assertIs(select_research_step(p, NOW), expansions[2])
        expansions[2]["state"] = "not_observed"
        self.assertIs(select_research_step(p, NOW), expansions[1])

    def test_foreground_continues_if_discovery_is_not_yet_due(self):
        control = step("paths", "control")
        p = plan(priority=[control], steps=[step("expansion", "region", not_before=FUTURE)], count=9)
        self.assertIs(select_research_step(p, NOW), control)

    def test_discovery_starts_without_waiting_for_an_empty_foreground(self):
        expansion = step("expansion", "region")
        p = plan(steps=[expansion], count=0)
        self.assertIs(select_research_step(p, NOW), expansion)

    def test_background_does_not_preempt_foreground_or_discovery(self):
        background = step("public_paths", "old-repair", background=True)
        candidate = step("candidates", "new-clients")
        expansion = step("expansion", "region")
        p = plan(priority=[background, candidate], steps=[expansion])
        self.assertIs(select_research_step(p, NOW), candidate)
        p["large_wave_scheduling"]["foreground_since_expansion"] = 2
        self.assertIs(select_research_step(p, NOW), expansion)
        candidate["state"] = "complete"
        expansion["state"] = "limited"
        self.assertIs(select_research_step(p, NOW), background)

    def test_future_steps_and_terminal_states_are_not_selected(self):
        p = plan(priority=[step("public_paths", "urgent", not_before=FUTURE),
                           step("paths", "checked", "complete"),
                           step("errors", "bounded", "limited"),
                           step("candidates", "unknown", "not_observed")],
                 steps=[step("expansion", "region", not_before=FUTURE),
                        step("paths", "historical", not_before=FUTURE)])
        self.assertIsNone(select_research_step(p, NOW))

    def test_selection_and_record_do_not_change_child_dependencies_or_limits(self):
        control = step("paths", "control", config={"max_gets": 200, "site_ids": [1, 2]},
                       children=[{"from_step": 0, "state": "paused"}])
        p = plan(priority=[control], steps=[step("expansion", "region", from_step=4)],
                 count=0)
        before = copy.deepcopy(p)
        self.assertIs(select_research_step(p, NOW.isoformat()), control)
        self.assertEqual(p, before)
        record_research_step(p, control)
        before["large_wave_scheduling"]["foreground_since_expansion"] = 1
        self.assertEqual(p, before)

    def test_persisted_progress_resumes_ratio_and_round_robin(self):
        p = plan(priority=[step("paths", "control")],
                 steps=[step("expansion", "a"), step("expansion", "b")], count=2, last="a")
        restored = json.loads(json.dumps(p))
        chosen = select_research_step(restored, NOW)
        self.assertIs(chosen, restored["steps"][1])
        record_research_step(restored, chosen)
        restored = json.loads(json.dumps(restored))
        self.assertEqual(restored["large_wave_scheduling"], {
            "foreground_children_per_expansion": 2, "foreground_since_expansion": 0, "last_expansion_id": "b"})
        self.assertEqual(select_research_step(restored, NOW)["id"], "control")

    def test_background_and_invalid_policies_cannot_change_collection_progress(self):
        background = step("paths", "old", background=True)
        p = plan(priority=[background])
        before = copy.deepcopy(p)
        record_research_step(p, background)
        self.assertEqual(p, before)
        for invalid in (None, {"foreground_children_per_expansion": 0},
                        {"foreground_since_expansion": -1}, {"foreground_since_expansion": True}):
            with self.subTest(invalid=invalid):
                p["large_wave_scheduling"] = invalid
                with self.assertRaises(ValueError):
                    select_research_step(p, NOW)


if __name__ == "__main__":
    unittest.main()
