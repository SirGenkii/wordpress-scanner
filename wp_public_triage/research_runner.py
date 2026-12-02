"""Resume stored research manifests with one bounded managed checkpoint.

The operational Python script is no longer required on a remote server. Only
validated identifiers and structured manifests are read from the corpus.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from .anomaly_campaign import create_anomaly_campaign, run_anomaly_campaign, wordpress_anomaly_report
from .candidate_collection import candidate_selection, create_plan as create_candidates, run_plan as run_candidates
from .corpus_expansion import _execution_indices, report as expansion_report, run_plan as run_expansion
from .dataforseo import ProviderError
from .error_search import run_error_search
from .exporting import atomic_write
from .front_analysis import FRONT_ANALYZER_VERSION
from .hunt import prepare_cached_qualifications
from .inventory_history import record_inventory_snapshot
from .paths import run_path_check
from .provider_settings import OperatorLimitDeferred, get_limits
from .public_business_links import run_public_business_links
from .repair_reporting import context_from_store, export_repair_report
from .research_scheduling import FINISHED, record_research_step, select_research_step
from .storage import dumps, now
from .target_reporting import export_anomaly_report


def _identity():
    try:
        ticks = int(Path("/proc/self/stat").read_text().rsplit(") ", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        ticks = None
    return {"pid": os.getpid(), "process_start_ticks": ticks, "started_at": now(),
            "phase": "starting", "phase_started_at": now(), "updated_at": now()}


def _save(store, key, plan, *, phase=None):
    timestamp = now()
    plan["updated_at"] = timestamp
    if phase and plan["worker"].get("phase") != phase:
        plan["worker"].update(phase=phase, phase_started_at=timestamp)
    if plan.get("worker"):
        plan["worker"]["updated_at"] = timestamp
    with store.transaction():
        store.db.execute("UPDATE metadata SET value=? WHERE key=?", (dumps(plan), key))


def _record_stop(store, key, plan, state, reason, *, not_before=None):
    # A signal can arrive just after committing a linked child and before the
    # caller updates its in-memory dictionary. Reload the committed manifest so
    # interruption handling cannot erase that durable parent/child relation.
    row = store.one("SELECT value FROM metadata WHERE key=?", (key,))
    retained = json.loads(row["value"]) if row else plan
    retained.update(state=state, stop_reason=reason)
    if not_before:
        retained["not_before"] = not_before
    _save(store, key, retained, phase="waiting" if state == "waiting" else state)


def expansion_requires_provider(store, campaign_id):
    manifest = expansion_report(store, campaign_id)
    step = next((manifest["steps"][index] for index in _execution_indices(manifest)
                 if manifest["steps"][index]["state"] not in FINISHED), None)
    return bool(step and step["kind"] in {"search", "business"} and step.get("provider") != "firecrawl")


def update_reports(store, *, prepare=True, inventory=None):
    """Publish current evidence after an explicit analysis/collection checkpoint."""
    retained = store.one("SELECT value FROM metadata WHERE key='managed_analysis_versions'")
    current = json.loads(retained["value"]) if retained else {}
    if prepare or current.get("front") != FRONT_ANALYZER_VERSION:
        prepare_cached_qualifications(store)
        inventory = None
        with store.transaction():
            store.db.execute("INSERT INTO metadata(key,value) VALUES ('managed_analysis_versions',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps({"front": FRONT_ANALYZER_VERSION, "at": now()}),))
    inventory = inventory if inventory is not None else wordpress_anomaly_report(store)
    directory = store.path.resolve().parent / "exports"
    export_anomaly_report(inventory, directory / "anomalies")
    repair = export_repair_report(inventory, directory / "repairs", observation_context=context_from_store(store, inventory))
    with store.transaction():
        record_inventory_snapshot(store, inventory)
        store.db.execute("INSERT INTO metadata(key,value) VALUES ('managed_inventory',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps({"generated_at": inventory["generated_at"], "summary": inventory["summary"]}),))
    return {**inventory, "repair_groups": repair["presentation"]["groups"]}


def _followup(store, metadata_key, plan, inventory):
    steps = plan["steps"] + plan.get("priority_queue", [])
    committed = {site for step in steps if step["kind"] in {"paths", "public_paths"} for site in step.get("site_ids", [])}
    excluded = set(plan.get("excluded_auto_path_site_ids", []))
    remaining = [site for site in inventory["unchecked_wordpress_site_ids"] if site not in committed | excluded]
    for start in range(0, len(remaining), 100):
        selected = remaining[start:start + 100]
        with store.transaction():
            from .paths import DEFAULT_PAGES_PER_SITE
            campaign = create_anomaly_campaign(store, selected, limit=len(selected),
                                              pages_per_site=min(DEFAULT_PAGES_PER_SITE, get_limits(store)["max_pages_per_site"]))
            staged = {**plan, "priority_queue": plan.get("priority_queue", []) +
                      [{"kind": "paths", "id": campaign, "state": "pending", "site_ids": selected}]}
            _save(store, metadata_key, staged)
        plan.update(staged)
    candidates = candidate_selection(store, limit=500)["selections"]
    if candidates:
        ids = [item["site_id"] for item in candidates]
        with store.transaction():
            campaign = create_candidates(store, ids, limit=len(ids))
            if not any(step["kind"] == "candidates" and step["id"] == campaign for step in plan.get("priority_queue", [])):
                staged = {**plan, "priority_queue": plan.get("priority_queue", []) +
                          [{"kind": "candidates", "id": campaign, "state": "pending", "site_ids": ids}]}
                _save(store, metadata_key, staged)
            else:
                staged = plan
        plan.update(staged)


def _wave_progress(store, plan):
    wave = plan.get("large_wave_20261129")
    if not wave:
        return
    rows = []
    for item in wave["waves"]:
        child = expansion_report(store, item["id"])
        batches = [step["batch_id"] for step in child["steps"] if step["kind"] in {"search", "business"} and step.get("batch_id")]
        marks = ",".join("?" for _ in batches)
        counts = store.rows("SELECT operation,state,COUNT(*) n FROM api_calls WHERE batch_id IN (" + marks + ") GROUP BY operation,state", batches) if batches else []
        done = lambda operation: sum(row["n"] for row in counts if row["operation"] == operation and row["state"] == "done")
        rows.append({"id": item["id"], "label": item["label"], "state": child["state"],
            "planned_queries": item["query_count"], "submitted_queries": done("search_submit"), "retrieved_queries": done("search_result"),
            "steps_finished": sum(step["state"] in FINISHED for step in child["steps"]), "steps_total": len(child["steps"]),
            "search_results": store.one("SELECT COUNT(*) n FROM discoveries WHERE batch_id IN (" + marks + ")", batches)["n"] if batches else 0})
    plan["large_wave_latest"] = {"at": now(), "waves": rows, "planned_queries": wave["new_queries"],
        "submitted_queries": sum(row["submitted_queries"] for row in rows),
        "retrieved_queries": sum(row["retrieved_queries"] for row in rows),
        "search_results": sum(row["search_results"] for row in rows), "current_repair_inventory": plan.get("last_inventory")}


def run_checkpoint(store, metadata_key, *, client=None, client_factory=None, progress=print):
    """Caller holds the existing runner lock. Never run code from a manifest."""
    if not isinstance(metadata_key, str) or not re.fullmatch(r"research:[A-Za-z0-9_-]{1,80}", metadata_key):
        raise ValueError("Campagne de recherche invalide")
    row = store.one("SELECT value FROM metadata WHERE key=?", (metadata_key,))
    if row is None:
        raise ValueError("Campagne de recherche inconnue")
    plan = json.loads(row["value"])
    if plan.get("state") == "complete" and plan.get("finished_at"):
        return {"state": "complete", "summary": plan.get("last_inventory")}
    if get_limits(store)["paused"]:
        return {"state": "paused", "reason": "Pause demandée ; aucun nouveau lot démarré"}
    plan["worker"] = _identity()
    plan.update(state="running", stop_reason=None)
    _save(store, metadata_key, plan)
    try:
        step = select_research_step(plan, datetime.now(timezone.utc))
        if step is None:
            waiting = [item for item in plan["steps"] + plan.get("priority_queue", []) if item["state"] not in FINISHED and item.get("not_before")]
            if waiting:
                plan.update(state="waiting", current=None, not_before=min(item["not_before"] for item in waiting))
                _save(store, metadata_key, plan, phase="waiting")
                return {"state": "waiting", "not_before": plan["not_before"]}
            inventory = update_reports(store, prepare=True)
            plan.update(last_inventory=inventory["summary"], last_inventory_at=inventory["generated_at"])
            _followup(store, metadata_key, plan, inventory)
            if select_research_step(plan, datetime.now(timezone.utc)) is not None:
                plan.update(state="paused", current=None)
                _save(store, metadata_key, plan, phase="waiting")
                return {"state": "paused", "summary": inventory["summary"]}
            plan.update(state="complete", current=None, finished_at=now())
            plan_id = metadata_key.split(":", 1)[1]
            summary_file = store.path.resolve().parent / "exports" / "research-final" / plan_id / "summary.json"
            atomic_write(summary_file, json.dumps({"generated_at": now(), "summary": inventory["summary"],
                "api_global": store.api_totals(), "analysis_export": "Disponible depuis l'interface Exports"}, ensure_ascii=False, indent=2) + "\n")
            plan["final_export_managed"] = {"summary": str(summary_file), "generated_at": now()}
            _wave_progress(store, plan)
            _save(store, metadata_key, plan, phase="complete")
            return {"state": "complete", "summary": inventory["summary"]}
        kind, ident = step["kind"], step["id"]
        if kind not in {"paths", "public_paths", "candidates", "expansion", "errors", "public_business_links"} or not re.fullmatch(r"[0-9a-f]{12}", ident):
            raise ValueError("Étape de recherche non reconnue")
        needs_provider = kind == "errors" or kind == "expansion" and expansion_requires_provider(store, ident)
        if needs_provider and client is None:
            if client_factory is None:
                raise ProviderError("Accès fournisseur requis pour cette étape de découverte")
            client = client_factory(store.path)
        phase = {"paths": "checking_paths", "public_paths": "checking_paths", "candidates": "collecting_candidates",
                 "expansion": "expanding_sources", "errors": "expanding_sources", "public_business_links": "collecting_candidates"}[kind]
        plan["current"] = {"kind": kind, "id": ident}
        _save(store, metadata_key, plan, phase=phase)
        if kind == "paths":
            result = run_anomaly_campaign(store, ident, stop_after_batches=1, progress=progress)
        elif kind == "public_paths":
            result = run_path_check(store, ident, progress=progress)
        elif kind == "candidates":
            result = run_candidates(store, ident, stop_after_batches=1, progress=progress)
        elif kind == "expansion":
            result = run_expansion(store, ident, client=client, stop_after_steps=1, progress=progress)
        elif kind == "errors":
            run_error_search(store, ident, client=client, progress=progress)
            result = {"state": store.batch(ident)["state"]}
        else:
            result = run_public_business_links(store, ident, progress=progress)
        step.update(state=result["state"], checked_at=now())
        if step["state"] in FINISHED | {"paused"}:
            record_research_step(plan, step)
        _save(store, metadata_key, plan, phase="publishing_reports")
        inventory = update_reports(store, prepare=kind in {"expansion", "candidates", "errors", "public_business_links"},
                                   inventory=result.get("global") if kind == "paths" else None)
        plan.update(last_inventory=inventory["summary"], last_inventory_at=inventory["generated_at"],
                    api_global=store.api_totals(), budget_policy=store.api_budget_status(), repair_groups=inventory.get("repair_groups"))
        _followup(store, metadata_key, plan, inventory)
        _wave_progress(store, plan)
        state = "paused" if step["state"] in FINISHED | {"paused"} else "stopped"
        plan.update(state=state, stop_reason=None if state == "paused" else "Enfant non terminé : " + step["state"])
        _save(store, metadata_key, plan, phase="waiting" if state == "paused" else "stopped")
        return {"state": state, "summary": inventory["summary"], "current": plan["current"]}
    except OperatorLimitDeferred as deferred:
        _record_stop(store, metadata_key, plan, "waiting", str(deferred), not_before=deferred.not_before)
        raise
    except KeyboardInterrupt:
        _record_stop(store, metadata_key, plan, "interrupted", "Interruption propre ; mêmes enfants conservés")
        raise
    except Exception:
        _record_stop(store, metadata_key, plan, "error", "Erreur de traitement ; reprise à vérifier")
        raise
