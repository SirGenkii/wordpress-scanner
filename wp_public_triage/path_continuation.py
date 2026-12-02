"""One explicit, bounded continuation of unfinished public path tasks.

Old observations, attempts, elapsed time and GET reservations remain immutable.
Only pending destinations without an observation receive a new execution budget;
the path engine counts the complete lineage for its per-site page ceiling.
"""
from __future__ import annotations

from copy import deepcopy
import json
import re

from .paths import LIMITS, _batch, _excluded_path_site_ids
from .refresh import _recent_refusal
from .storage import dumps, fingerprint, now


VERSION = "path-continuation-1"
_BATCH_ID = re.compile(r"[0-9a-f]{12}\Z")
_JOB_ID = re.compile(r"[0-9a-f]{32}\Z")


class NoPendingPaths(ValueError):
    """The parent contains no admissible unobserved task to continue."""


def _lineage(store, parent_batch_id):
    """Validate the immutable chain, returning oldest parent first."""
    lineage, seen, ident = [], set(), parent_batch_id
    while ident is not None:
        if not isinstance(ident, str) or not _BATCH_ID.fullmatch(ident) or ident in seen:
            raise ValueError("Lignée de parcours invalide")
        if len(seen) >= 1000:
            raise ValueError("Lignée de parcours trop longue")
        seen.add(ident)
        batch = _batch(store, ident)
        lineage.append(batch)
        ident = batch["config"].get("continuation_parent_batch_id")
    lineage.reverse()
    for index, batch in enumerate(lineage):
        expected = [entry["id"] for entry in lineage[:index]]
        if batch["config"].get("continuation_batch_ids", []) != expected:
            raise ValueError("Ancêtres de parcours incohérents")
    return lineage


def _pending(store, parent_batch_id):
    lineage = _lineage(store, parent_batch_id)
    parent = lineage[-1]
    config = parent["config"]
    selected = {row["site_id"] for row in config.get("refresh_selections", [])}
    allowed = selected - _excluded_path_site_ids(config)
    ids = [row["id"] for row in lineage]
    marks = ",".join("?" for _ in ids)
    observed = {row["url"] for row in store.rows(
        "SELECT DISTINCT t.url FROM tasks t JOIN observations o ON o.task_id=t.id "
        "WHERE t.batch_id IN (" + marks + ")", ids)}
    pending = []
    for task in store.rows("""SELECT t.* FROM tasks t
            WHERE t.batch_id=? AND t.kind='site_page'
            AND t.state IN ('pending','running') AND t.attempts<2
            AND NOT EXISTS(SELECT 1 FROM observations o WHERE o.task_id=t.id)
            ORDER BY t.priority,t.id""", (parent_batch_id,)):
        if task["url"] in observed or _recent_refusal(store, task["url"]) is not None:
            continue
        edges = []
        for edge in store.rows("SELECT * FROM task_edges WHERE task_id=? ORDER BY id", (task["id"],)):
            evidence = json.loads(edge["evidence_json"])
            # A shared task remains allowed only for an explicitly selected,
            # non-excluded site. Preserve all its admissible source edges.
            if evidence.get("site_id") in allowed:
                edges.append((edge, evidence))
        if edges:
            pending.append((task, edges))
    return parent, ids, pending


def pending_path_count(store, parent_batch_id, *, limits=None):
    """Count admissible destinations under the same ceiling as creation.

    Without current limits, retain the parent's saved page ceiling. Supplying
    the UI ceiling can only reduce it; counting never changes saved quotas.
    """
    parent, ancestors, pending = _pending(store, parent_batch_id)
    page_limit = (parent["config"]["pages_per_site"] if limits is None
                  else _limits(parent, limits)["pages_per_site"])
    return len(_cap_pending(store, ancestors, pending, page_limit))


def _limits(parent, limits):
    if not isinstance(limits, dict) or set(limits) - {"max_gets", "max_seconds", "task_seconds", "pages_per_site", "max_api_calls"}:
        raise ValueError("Limites de continuation requises")
    selected = {}
    for key in ("max_gets", "max_seconds", "task_seconds", "pages_per_site"):
        value = limits.get(key, parent["config"][key])
        if type(value) is not int or value < 1:
            raise ValueError("Limite de continuation invalide : " + key)
        selected[key] = min(value, LIMITS[key])
    selected["task_seconds"] = min(selected["task_seconds"], selected["max_seconds"])
    selected["pages_per_site"] = min(selected["pages_per_site"], parent["config"]["pages_per_site"])
    return selected


def _cap_pending(store, ancestors, pending, page_limit):
    """A lowered ceiling keeps original committed slots, without replacement."""
    slots = {}
    for batch_id in ancestors:
        for row in store.rows("""SELECT t.url,e.evidence_json FROM tasks t
                JOIN task_edges e ON e.task_id=t.id WHERE t.batch_id=? AND t.kind='site_page'
                ORDER BY t.id,e.id""", (batch_id,)):
            site_id = json.loads(row["evidence_json"]).get("site_id")
            if type(site_id) is int:
                urls = slots.setdefault(site_id, {})
                urls.setdefault(row["url"], len(urls))
    bounded = []
    for task, edges in pending:
        edges = [(edge, evidence) for edge, evidence in edges
                 if slots.get(evidence["site_id"], {}).get(task["url"], page_limit) < page_limit]
        if edges:
            bounded.append((task, edges))
    return bounded


def create_path_continuation(store, parent_batch_id, *, limits, owner_job_id):
    """Persist one fresh execution tranche, never grant replacement attempts.

    The caller owns the runner lock and rechecks human exclusions before each
    admission. Replaying a request for the same parent returns its existing
    child, including a finished child; continue that child for another tranche.
    """
    if not isinstance(owner_job_id, str) or not _JOB_ID.fullmatch(owner_job_id):
        raise ValueError("Identifiant du propriétaire de continuation invalide")
    key = "path_continuation:" + fingerprint(parent_batch_id)
    with store.transaction():
        retained = store.one("SELECT value FROM metadata WHERE key=?", (key,))
        if retained:
            pointer = json.loads(retained["value"])
            if pointer.get("owner_job_id") != owner_job_id:
                raise ValueError("Ce lot possède déjà une continuation avec un autre propriétaire")
            child = _batch(store, pointer["batch_id"])
            if (pointer.get("version") != VERSION or child["config"].get("continuation_parent_batch_id") != parent_batch_id
                    or child["config"].get("continuation_owner_job_id") != owner_job_id):
                raise ValueError("Continuation de parcours incohérente")
            return child["id"]
        parent, ancestors, tasks = _pending(store, parent_batch_id)
        selected_limits = _limits(parent, limits)
        tasks = _cap_pending(store, ancestors, tasks, selected_limits["pages_per_site"])
        if not tasks:
            raise NoPendingPaths("Aucune page publique restante et autorisée à continuer")
        config = {**deepcopy(parent["config"]), **selected_limits,
                  "continuation_policy": VERSION,
                  "continuation_parent_batch_id": parent_batch_id,
                  "continuation_batch_ids": ancestors,
                  "continuation_owner_job_id": owner_job_id,
                  "continuation_created_at": now()}
        child = store.create_batch(config, source="path_check")
        for task, edges in tasks:
            for edge, evidence in edges:
                task_id = store.enqueue(child, task["agency_id"], task["url"], task["kind"],
                    depth=task["depth"], priority=task["priority"], parent_task_id=edge["parent_task_id"],
                    discovery_id=edge["discovery_id"], evidence=evidence)
            store.db.execute("UPDATE tasks SET attempts=? WHERE id=?", (task["attempts"], task_id))
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", (key, dumps({
            "version": VERSION, "parent_batch_id": parent_batch_id, "batch_id": child,
            "owner_job_id": owner_job_id, "created_at": now()})))
        return child
