"""Choose one existing research job, without changing its scope or limits.

The large-wave policy is an explicit operational amendment. Plans without it
keep the historical ordering. Selection is read-only; record a successful child
after execution to retain the scheduling position across interruptions.
"""
from __future__ import annotations

from datetime import datetime


FINISHED = {"complete", "limited", "not_observed"}
PRIORITY = {"public_paths": 0, "paths": 1, "candidates": 2,
            "public_business_links": 2, "errors": 3}
FOREGROUND_CHILDREN = {"paths", "candidates", "public_business_links", "errors"}


def _policy(plan):
    if "large_wave_scheduling" not in plan:
        return None
    policy = plan["large_wave_scheduling"]
    if not isinstance(policy, dict):
        raise ValueError("Politique d’ordonnancement invalide")
    maximum = policy.get("foreground_children_per_expansion", 2)
    count = policy.get("foreground_since_expansion", 0)
    if type(maximum) is not int or maximum < 1 or type(count) is not int or count < 0:
        raise ValueError("Compteurs d’ordonnancement invalides")
    if policy.get("last_expansion_id") is not None and not isinstance(policy["last_expansion_id"], str):
        raise ValueError("Dernier plan d’élargissement invalide")
    return policy


def _due(step, at):
    return not step.get("not_before") or at >= datetime.fromisoformat(step["not_before"])


def _available(step, at):
    return step["state"] not in FINISHED and _due(step, at)


def _legacy_step(plan, at, priority):
    # Characterize the original driver's ordering, including its historical
    # treatment of the main steps. The explicit policy below adds their due check.
    step = next((s for s in priority if _available(s, at) and not s.get("background")), None)
    if step is None:
        step = next((s for s in plan["steps"] if s["kind"] == "expansion"
                     and s["state"] not in FINISHED), None)
    if step is None:
        step = next((s for s in priority if _available(s, at)), None)
    if step is None:
        step = next((s for s in plan["steps"] if s["state"] not in FINISHED), None)
    return step


def _next_expansion(plan, policy, at):
    # Retain finished entries in the ordering so a persisted last id still
    # points to the correct successor after that plan has completed.
    expansions = [s for s in plan["steps"] if s["kind"] == "expansion"]
    if not expansions:
        return None
    last = policy.get("last_expansion_id")
    previous = next((i for i, s in enumerate(expansions) if s["id"] == last), -1)
    for offset in range(1, len(expansions) + 1):
        step = expansions[(previous + offset) % len(expansions)]
        if not step.get("background") and _available(step, at):
            return step
    return None


def select_research_step(plan, at):
    """Return an original step dictionary, or None, with no plan mutation.

    ``at`` is an aware datetime or an ISO datetime string. It is supplied by the
    caller so due decisions can be checked and reproduced without reading a clock.
    """
    if isinstance(at, str):
        at = datetime.fromisoformat(at)
    if not isinstance(at, datetime):
        raise ValueError("Date d’ordonnancement invalide")
    priority = sorted(plan.get("priority_queue", []), key=lambda s: PRIORITY[s["kind"]])
    policy = _policy(plan)
    if policy is None:
        return _legacy_step(plan, at, priority)

    urgent = next((s for s in priority if s["kind"] == "public_paths"
                   and not s.get("background") and _available(s, at)), None)
    if urgent is not None:
        return urgent
    foreground = next((s for s in priority if not s.get("background") and _available(s, at)), None)
    expansion = _next_expansion(plan, policy, at)
    if (expansion is not None and
            (foreground is None or policy.get("foreground_since_expansion", 0)
             >= policy.get("foreground_children_per_expansion", 2))):
        return expansion
    if foreground is not None:
        return foreground
    background = next((s for s in priority if _available(s, at)), None)
    if background is not None:
        return background
    # Older historical jobs remain the last fallback. A background expansion,
    # if present, also remains runnable once normal discovery has finished.
    return next((s for s in plan["steps"] if _available(s, at)), None)


def record_research_step(plan, step):
    """Record scheduling progress after success; change no job or quota field."""
    policy = _policy(plan)
    if policy is None:
        return
    if step["kind"] == "expansion":
        policy["foreground_since_expansion"] = 0
        policy["last_expansion_id"] = step["id"]
    elif not step.get("background") and step["kind"] in FOREGROUND_CHILDREN:
        policy["foreground_since_expansion"] = policy.get("foreground_since_expansion", 0) + 1
