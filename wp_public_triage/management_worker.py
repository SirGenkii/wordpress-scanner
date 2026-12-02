"""Run durable web requests one bounded checkpoint at a time.

This executable is a separate service from HTTP. The existing runner lock keeps
it idle while another collector owns the corpus; queue operations stay usable.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import time

from .cli import runner_lock
from .collection import collect_page
from .dataforseo import DataForSEOClient, ProviderError
from .management import PREFIX, _jobs, _save, get_job
from .storage import BudgetExceeded, Store, dumps, now, site_key


DONE = {"complete", "limited", "not_observed"}


def _identity():
    try:
        ticks = int(Path("/proc/self/stat").read_text().rsplit(") ", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        ticks = None
    return {"pid": os.getpid(), "process_start_ticks": ticks, "started_at": now()}


def _client(db_path):
    from .provider_settings import provider_credentials
    return DataForSEOClient(provider_credentials(db_path))


def _new_campaign(store, job):
    """New UI requests get fresh parents; resuming is a separate operation."""
    from .business import business_configuration
    from .campaigns import campaign_configuration
    from .corpus_expansion import POLICY, _save as save_plan
    from .management import _limit_ceiling
    if job.get("campaign_id"):
        return job["campaign_id"]
    payload = job["payload"]
    ceiling = _limit_ceiling(store)
    limits = {key: min(value, ceiling[key]) for key, value in payload["limits"].items()}
    campaign_id = job["id"][:12]
    if store.one("SELECT key FROM metadata WHERE key=?", ("corpus_expansion:" + campaign_id,)):
        raise ValueError("Collision d'identifiant de campagne")
    plan = {"id": campaign_id, "policy": POLICY, "managed_job_id": job["id"],
            "discovery_channel": payload["channel"], "discovery_profile": payload.get("profile"),
            "discovery_provider": payload.get("provider", "dataforseo"),
            "discovery_category": payload.get("category"), "discovery_technology": payload.get("technology"),
            "discovery_result_limit": payload.get("result_limit"),
            "created_at": now(), "state": "pending", "max_api_calls": limits["max_api_calls"],
            "max_cost_usd": "0.1", "baseline": {
                "site_ids": [row["id"] for row in store.db.execute("SELECT id FROM sites ORDER BY id")],
                "observations": store.one("SELECT COUNT(*) n FROM observations")["n"],
                "api_global": store.api_totals()}, "steps": []}
    with store.transaction():
        for selected in payload["steps"]:
            step = {**selected, "batch_id": None, "state": "pending"}
            if step["kind"] in {"search", "business"}:
                if selected.get("database_request") is not None:
                    from .database_discovery import database_discovery_configuration
                    config = database_discovery_configuration(**selected["database_request"], max_api_calls=limits["max_api_calls"])
                    if step["city"] != config["city"] or step["activity"] != config["activity"]:
                        raise ValueError("La source et le contexte du lot sont incohérents")
                    step["database_contract"] = config["database_discovery_kind"]
                    source = "business"
                elif selected.get("discovery_request") is not None:
                    from .discovery_profiles import discovery_profile_configuration
                    config = discovery_profile_configuration(selected["discovery_request"], max_api_calls=limits["max_api_calls"])
                    if step["city"] != config["city"] or step["activity"] != config["activity"]:
                        raise ValueError("Le profil et le contexte du lot sont incohérents")
                    source = "business"
                elif step["kind"] == "search":
                    config = campaign_configuration(step["cities"], max_api_calls=limits["max_api_calls"])
                    source = "dataforseo"
                else:
                    config = business_configuration(step["city"], step["activity"], max_api_calls=limits["max_api_calls"])
                    config.update(queries=[f"{config['activity']} {config['city']} site officiel"],
                                  business_query_policy="own-site-suffix-1", poll_seconds=60)
                    source = "business"
                if step.get("provider") == "firecrawl":
                    result_limit = step["result_limit"]
                    config.update(search_provider="firecrawl", firecrawl_result_limit=result_limit)
                    if step["kind"] == "search":
                        query = f"agence WordPress réalisations {config['city']}"
                        config.update(queries=[query], search_city_by_query={query: config["city"]})
                        source = "firecrawl"
                    else:
                        config["max_businesses"] = min(50, result_limit)
                for key in ("max_gets", "max_seconds", "task_seconds"):
                    config[key] = min(config[key], limits[key])
                config.update(managed_campaign_id=campaign_id,
                              managed_api_call_allowance=limits["max_api_calls"])
                step["batch_id"] = store.create_batch(config, source=source)
            plan["steps"].append(step)
        save_plan(store, plan)
        current = get_job(store, job["id"])
        current.update(campaign_id=campaign_id, effective_limits=limits)
        _save(store, current)
    return campaign_id


def _prepare_growth(store, job, campaign_id):
    from .corpus_expansion import _child, _execution_indices, report
    plan = report(store, campaign_id)
    for index in _execution_indices(plan):
        step = plan["steps"][index]
        if step["state"] in DONE:
            continue
        if step["kind"] != "grow" or step.get("batch_id"):
            return
        parent = step.get("parent") or plan["steps"][step["from_step"]]["batch_id"]
        if parent is None or not store.one("SELECT id FROM discoveries WHERE batch_id=? LIMIT 1", (parent,)):
            return
        with store.transaction():
            child = _child(store, plan, index)
            config = store.batch(child)["config"]
            for key in ("max_gets", "max_seconds", "task_seconds"):
                config[key] = min(config[key], job["effective_limits"][key])
            store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), child))
        return


def _recheck(store, job, progress):
    from .front import create_front_check, run_front_check
    from .paths import create_path_check, run_path_check
    from .refresh import create_refresh, run_refresh
    from .qualification import qualify_batch
    from .front import analyze_front_batch
    child = job.get("batch_id")
    mode = job["payload"]["mode"]
    if child is None:
        from .management import _limit_ceiling
        ceiling = _limit_ceiling(store)
        limits = {key: min(value, ceiling[key]) for key, value in job["payload"]["limits"].items()}
        with store.transaction():
            # A source-only agency is not a client. A savepoint ensures a failed
            # client-scope validation leaves no half-created child behind.
            store.db.execute("SAVEPOINT management_client_recheck")
            try:
                if mode == "paths":
                    child = create_path_check(store, "all", [job["payload"]["site_id"]], limits["pages_per_site"])
                elif mode == "front":
                    child = create_front_check(store, "all", [job["payload"]["site_id"]])
                else:
                    child = create_refresh(store, "all", [job["payload"]["site_id"]])
            except ValueError:
                store.db.execute("ROLLBACK TO management_client_recheck")
                store.db.execute("RELEASE management_client_recheck")
                child = _create_source_entry_check(store, job["payload"]["site_id"], limits, mode)
            else:
                store.db.execute("RELEASE management_client_recheck")
            config = store.batch(child)["config"]
            for key in ("max_gets", "max_seconds", "task_seconds"):
                config[key] = min(config[key], limits[key])
            store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), child))
            current = get_job(store, job["id"])
            current["batch_id"] = child
            _save(store, current)
    source_only = store.batch(child)["source"] == "source_check"
    if source_only:
        result = _run_source_entry(store, child, progress)
    elif mode == "paths":
        result = run_path_check(store, child, progress=progress)
    elif mode == "front":
        result = run_front_check(store, child, progress=progress)
    else:
        result = run_refresh(store, child, progress=progress)
    qualify_batch(store, child)
    analyze_front_batch(store, child)
    return {"state": store.batch(child)["state"], "batch_id": child,
            "site_id": job["payload"]["site_id"], "mode": mode,
            "scope": "known_source_entry" if source_only else "published_client_paths",
            "limitations": ["Source d'agence revérifiée sur une seule URL déjà observée ; aucun parcours client ni nouvelle relation créé."] if source_only else []}


def _create_source_entry_check(store, site_id, limits, requested_mode):
    from urllib.parse import urlsplit
    from .pipeline import configuration
    rows = store.rows("""SELECT t.id,t.agency_id,t.url,o.id observation_id,o.observed_at,s.identity_key
        FROM tasks t JOIN observations o ON o.task_id=t.id
        JOIN organizations a ON a.id=t.agency_id JOIN sites s ON s.id=a.site_id
        WHERE s.id=? AND t.kind IN ('agency','portfolio','project','qualification')
        ORDER BY o.id DESC""", (site_id,))
    known = []
    for row in rows:
        try:
            if site_key(row["url"]) == row["identity_key"]:
                known.append(row)
        except ValueError:
            pass
    if not known:
        raise ValueError("Aucune URL publique admissible déjà observée pour ce site ; aucune URL n'a été devinée")
    roots = [row for row in known if urlsplit(row["url"]).path in {"", "/"} and not urlsplit(row["url"]).query]
    origin = (roots or known)[0]
    config = configuration(city="Revérification d'une source connue", search_mode="standard")
    config.update(max_gets=min(18, limits["max_gets"]), max_seconds=min(180, limits["max_seconds"]),
                  task_seconds=min(20, limits["task_seconds"]), max_depth=0,
                  source_recheck_site_id=site_id, requested_mode=requested_mode)
    batch = store.create_batch(config, source="source_check")
    store.enqueue(batch, origin["agency_id"], origin["url"], "agency", priority=0,
                  parent_task_id=origin["id"], evidence={"kind": "known_source_recheck", "site_id": site_id,
                  "source_observation_id": origin["observation_id"], "source_observed_at": origin["observed_at"],
                  "source_url": origin["url"], "scope": "one_observed_source_entry"})
    return batch


def _run_source_entry(store, batch_id, progress):
    from .pipeline import RequestReservation, record_page
    from .refresh import _recent_refusal
    store.recover(batch_id)
    batch = store.batch(batch_id)
    config = batch["config"]
    start = time.monotonic()
    state = "complete"
    try:
        with store.transaction():
            store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (time.time(), batch_id))
        task = store.one("SELECT * FROM tasks WHERE batch_id=? AND state='pending' ORDER BY id LIMIT 1", (batch_id,))
        if task is not None:
            remaining = config["max_seconds"] - batch["elapsed_seconds"]
            if remaining <= 0:
                raise BudgetExceeded("Durée persistante de revérification atteinte")
            page = _recent_refusal(store, task["url"])
            gets = store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and gets >= config["max_gets"]:
                raise BudgetExceeded("Budget GET de revérification atteint")
            if task["attempts"] >= 2:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?", (now(), task["id"]))
            else:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
                progress("Revérification d'une source connue")
                if page is None:
                    page = collect_page(task["url"], seconds=min(config["task_seconds"], remaining),
                                        max_requests=min(18, config["max_gets"] - gets),
                                        before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]))
                # The durable task retains its real agency provenance. The
                # single-page collection role suppresses reference discovery;
                # it does not make this source a client or create relations.
                record_page(store, {**task, "kind": "site_page"}, page)
    except BudgetExceeded:
        state = "limited"
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?",
                             (state, batch["elapsed_seconds"] + time.monotonic() - start, batch_id))
    return {"state": state, "batch_id": batch_id}


def _campaign_source_site_ids(store, source_batch_ids):
    """Active clients explicitly published by this discovery plan, never all WP."""
    if not source_batch_ids:
        return set()
    marks = ",".join("?" for _ in source_batch_ids)
    selected = {row["site_id"] for row in store.rows("""SELECT DISTINCT r.site_id
        FROM claims c JOIN relations r ON r.id=c.relation_id
        JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id
        WHERE t.batch_id IN (""" + marks + """) AND r.site_id IS NOT NULL
        AND COALESCE((SELECT a.state FROM claim_assessments a WHERE a.claim_id=c.id
                      ORDER BY a.id DESC LIMIT 1),'active')='active'
        AND COALESCE((SELECT v.decision FROM reviews v WHERE v.relation_id=r.id
                      ORDER BY v.id DESC LIMIT 1),'not_reviewed')!='rejected'""", source_batch_ids)}
    from .business import business_report
    for batch_id in source_batch_ids:
        if store.batch(batch_id)["source"] != "business":
            continue
        for target in business_report(store, batch_id)["targets"]:
            if (target.get("review") or {}).get("decision") != "rejected":
                selected.add(target["site_id"])
    return selected


def _campaign_path_outcome(job, *, inventory_summary=None):
    campaigns = job.get("path_campaigns", [])
    finished = sum(item["state"] in DONE for item in campaigns)
    bounded = job.get("discovery_summary", {}).get("discovery_limited", False)
    state = ("paused" if finished < len(campaigns) else
             "limited" if bounded or any(item["state"] == "limited" for item in campaigns) else "complete")
    outcome = {**job.get("discovery_summary", {}), "state": state, "phase": "checking_paths",
               "campaign_id": job["campaign_id"], "path_sites": len(job.get("path_site_ids", [])),
               "path_campaigns_finished": finished, "path_campaigns_total": len(campaigns)}
    if not campaigns:
        outcome["path_note"] = "Aucun WordPress éligible issu des provenances de cette campagne à contrôler"
    if inventory_summary is not None:
        outcome["inventory_summary"] = inventory_summary
    return outcome


def _initialize_campaign_paths(store, job, discovery, inventory):
    """Freeze a proved finite selection, with atomic durable parent pointers."""
    from .anomaly_campaign import _create_campaign_from_inventory, _load, _save as save_paths
    from .management import _limit_ceiling
    if "path_campaigns" in job:
        return _campaign_path_outcome(job, inventory_summary=inventory["summary"])
    source_batch_ids = list(dict.fromkeys(step["batch_id"] for step in discovery["steps"]
                                        if step["kind"] in {"search", "business", "grow"} and step.get("batch_id")))
    scoped = _campaign_source_site_ids(store, source_batch_ids)
    selected = sorted(scoped & set(inventory["eligible_wordpress_site_ids"]))
    ceiling = _limit_ceiling(store)
    effective = {key: min(value, ceiling[key]) for key, value in job["effective_limits"].items()}
    with store.transaction():
        campaigns = []
        for offset in range(0, len(selected), 100):
            site_ids = selected[offset:offset + 100]
            campaign = _create_campaign_from_inventory(store, inventory, site_ids,
                                                       limit=len(site_ids), pages_per_site=effective["pages_per_site"])
            manifest = _load(store, campaign)
            manifest.update(managed_job_id=job["id"], managed_campaign_id=job["campaign_id"],
                            max_gets=len(manifest["groups"]) * min(200, effective["max_gets"]),
                            max_seconds=len(manifest["groups"]) * min(600, effective["max_seconds"]))
            save_paths(store, manifest)
            campaigns.append({"id": campaign, "site_ids": site_ids, "state": "pending"})
        current = get_job(store, job["id"])
        current.update(phase="checking_paths", path_campaigns=campaigns, path_site_ids=selected,
                       path_source_batch_ids=source_batch_ids, path_effective_limits=effective,
                       path_checks_initialized_at=now(),
                       discovery_summary={"steps_finished": sum(step["state"] in DONE for step in discovery["steps"]),
                                          "steps_total": len(discovery["steps"]),
                                          "discovery_limited": any(step["state"] == "limited" for step in discovery["steps"])})
        if isinstance(current.get("worker"), dict):
            current["worker"].update(phase="checking_paths", phase_started_at=current["path_checks_initialized_at"], updated_at=now())
        _save(store, current)
    # Initializing this phase never performs a page visit in the discovery turn.
    return _campaign_path_outcome(current, inventory_summary=inventory["summary"])


def _prepare_campaign_path_child(store, job, campaign_id):
    """Create/cap only a new child; preserve every existing child's saved quota."""
    from .anomaly_campaign import _load, _save as save_paths
    from .management import _limit_ceiling
    from .paths import create_path_check
    allowed = _campaign_source_site_ids(store, job["path_source_batch_ids"])
    manifest = _load(store, campaign_id)
    with store.transaction():
        for group in manifest["groups"]:
            if group["state"] in DONE:
                continue
            selected = [site_id for site_id in group["site_ids"] if site_id in allowed]
            excluded = set(group["site_ids"]) - set(selected)
            if excluded:
                manifest["excluded_site_ids"] = sorted(set(manifest.get("excluded_site_ids", [])) | excluded)
            if group["batch_id"] is None:
                if not selected:
                    group.update(state="complete", excluded_reason="Provenances devenues inactives ou exclusion humaine")
                    continue
                ceiling = _limit_ceiling(store)
                limits = {key: min(value, ceiling[key]) for key, value in job["path_effective_limits"].items()}
                group["site_ids"] = selected
                child = create_path_check(store, "all", selected, limits["pages_per_site"])
                config = store.batch(child)["config"]
                for key in ("max_gets", "max_seconds", "task_seconds"):
                    config[key] = min(config[key], limits[key])
                config.update(managed_campaign_id=job["campaign_id"],
                              managed_api_call_allowance=limits["max_api_calls"])
                store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), child))
                group["batch_id"] = child
            else:
                # The path engine applies this guard after local recovery and
                # before each admission. Updating this selection never changes
                # the already saved child's page/GET/time quotas.
                config = store.batch(group["batch_id"])["config"]
                if config.get("excluded_path_site_ids", []) != sorted(excluded):
                    config["excluded_path_site_ids"] = sorted(excluded)
                    store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), group["batch_id"]))
            save_paths(store, manifest)
            return
        save_paths(store, manifest)


def _run_campaign_paths(store, job, progress):
    from .anomaly_campaign import run_anomaly_campaign
    from .research_runner import update_reports
    candidate = next((item for item in job["path_campaigns"] if item["state"] not in DONE), None)
    if candidate is None:
        return _campaign_path_outcome(job)
    with store.transaction():
        current = get_job(store, job["id"])
        current.update(phase="checking_paths", current_path_campaign_id=candidate["id"])
        if isinstance(current.get("worker"), dict):
            current["worker"].update(phase="checking_paths", phase_started_at=current["path_checks_initialized_at"], updated_at=now())
        _save(store, current)
    _prepare_campaign_path_child(store, current, candidate["id"])
    # This caller publishes the corpus report after updating the managed job.
    result = run_anomaly_campaign(store, candidate["id"], progress=progress, stop_after_batches=1,
                                  include_report=False)
    state = result["state"]
    if state in DONE and any(group["state"] == "limited" for group in result["campaign"]["groups"]):
        state = "limited"
    with store.transaction():
        current = get_job(store, job["id"])
        next(item for item in current["path_campaigns"] if item["id"] == candidate["id"])["state"] = state
        _save(store, current)
    outcome = _campaign_path_outcome(current)
    if job["payload"].get("provider") == "firecrawl" and outcome["state"] == "paused":
        return outcome
    inventory = update_reports(store, prepare=True)
    return _campaign_path_outcome(current, inventory_summary=inventory["summary"])


def _prepare_path_continuations(store, job):
    """An explicit resume allocates a fresh finite child, never resets a ledger."""
    from .anomaly_campaign import _load, _save as save_paths
    from .path_continuation import NoPendingPaths, create_path_continuation, pending_path_count
    request = job.get("continuation_requested")
    if not request:
        return job
    created = []
    with store.transaction():
        for item in job.get("path_campaigns", []):
            manifest = _load(store, item["id"])
            resumed = False
            for group in manifest["groups"]:
                parent = group.get("batch_id")
                if group.get("state") != "limited" or not parent or not pending_path_count(store, parent):
                    continue
                try:
                    child = create_path_continuation(store, parent, limits=request["limits"], owner_job_id=job["id"])
                except NoPendingPaths:
                    continue
                group.setdefault("batch_history", []).append(parent)
                group.update(batch_id=child, state="pending")
                created.append({"parent_batch_id": parent, "batch_id": child})
                resumed = True
            if resumed:
                manifest["state"] = "pending"
                item["state"] = "pending"
                save_paths(store, manifest)
        current = get_job(store, job["id"])
        current["path_campaigns"] = job.get("path_campaigns", [])
        current.setdefault("continuation_history", []).append({**request, "prepared_at": now(), "batches": created})
        current.pop("continuation_requested", None)
        _save(store, current)
    return current


def _dispatch(store, job, client_factory, progress):
    if job["kind"] in {"campaign", "expansion"}:
        from .corpus_expansion import run_plan
        if job["kind"] == "campaign":
            campaign_id = _new_campaign(store, job)
            job = get_job(store, job["id"])
            if "path_campaigns" in job:
                job = _prepare_path_continuations(store, job)
                return _run_campaign_paths(store, job, progress)
            _prepare_growth(store, job, campaign_id)
            from .provider_lane import prepare_provider_job
            from .corpus_expansion import report as source_plan
            plan = source_plan(store, campaign_id)
            next_step = next((step for step in plan["steps"] if step["state"] not in DONE), None)
            if next_step and next_step.get("batch_id"):
                batch = store.batch(next_step["batch_id"])
                if batch["active_started_at"] is not None:
                    store.recover(batch["id"])
            preparation = prepare_provider_job(store, job["id"], client_factory=client_factory, progress=progress,
                                               look_ahead=job["payload"].get("provider") != "firecrawl")
            if preparation.get("phase") == "paused":
                return {"state": "paused", "provider_lane": preparation}
            if preparation.get("phase") in {"waiting", "deferred"} and preparation.get("not_before"):
                return {"state": "waiting", "not_before": preparation["not_before"], "provider_lane": preparation}
            if preparation.get("phase") in {"limited", "error"}:
                return {"state": "limited" if preparation["phase"] == "limited" else "stopped", "provider_lane": preparation}
        else:
            campaign_id = job["payload"]["campaign_id"]
        from .research_runner import expansion_requires_provider
        client = client_factory(store.path) if expansion_requires_provider(store, campaign_id) else None
        result = run_plan(store, campaign_id, client=client,
                          progress=progress, stop_after_steps=1)
        outcome = {"state": result["state"], "campaign_id": campaign_id,
                "steps_finished": sum(step["state"] in DONE for step in result["steps"]),
                "steps_total": len(result["steps"])}
        # Source children already qualify their own evidence at each slice.
        # Rebuild the corpus-wide report when Firecrawl finishes discovery.
        publish = result["state"] in DONE or (result["state"] == "paused" and job["payload"].get("provider") != "firecrawl")
        if publish:
            from .research_runner import update_reports
            inventory = update_reports(store, prepare=True)
            outcome["inventory_summary"] = inventory["summary"]
            if job["kind"] == "campaign" and result["state"] == "complete":
                return _initialize_campaign_paths(store, job, result, inventory)
        return outcome
    if job["kind"] == "recheck":
        result = _recheck(store, job, progress)
        if result["state"] in DONE | {"paused"}:
            from .research_runner import update_reports
            result["inventory_summary"] = update_reports(store, prepare=True)["summary"]
        return result
    if job["kind"] == "export":
        from .analysis_export import build_analysis_archive
        return {"state": "complete", **build_analysis_archive(store, job["id"], job["payload"])}
    if job["kind"] == "research":
        from .research_runner import run_checkpoint
        return run_checkpoint(store, job["payload"]["metadata_key"],
                              client_factory=client_factory, progress=progress)
    raise ValueError("Type de tâche non reconnu")


def run_once(db_path, *, client_factory=None, dispatch=None):
    """One owned checkpoint; return waiting without touching another runner."""
    client_factory = client_factory or _client
    dispatch = dispatch or _dispatch
    with ExitStack() as locks:
        try:
            locks.enter_context(runner_lock(str(db_path) + ".management-worker"))
        except ValueError:
            return {"state": "waiting", "reason": "Un autre worker web est actif", "worked": False}
        with Store(db_path) as store:
            from .provider_settings import OperatorLimitDeferred, get_limits
            paused = get_limits(store)["paused"]
            with store.transaction():
                jobs = _jobs(store)
                # Under our separate worker lock no live web worker owns a
                # checkpoint. The legacy collector never touches these jobs.
                for job in jobs:
                    if (job["state"] in {"running", "pausing", "cancelling"}
                            or job["state"] == "interrupted" and job.get("requested_state") == "running"):
                        requested = job.get("requested_state", "running")
                        job["state"] = {"paused": "paused", "cancelled": "cancelled"}.get(requested, "queued")
                        if job["state"] == "cancelled":
                            job["finished_at"] = now()
                        _save(store, job)
                clock = datetime.now(timezone.utc)
                def due(candidate):
                    value = candidate.get("not_before")
                    if not value:
                        return candidate["state"] == "queued"
                    try:
                        at = datetime.fromisoformat(value)
                        return at.tzinfo is not None and at <= clock
                    except (ValueError, TypeError):
                        return False
                candidates = [job for job in jobs if job["state"] in {"queued", "waiting"} and due(job)
                              and (not paused or job["kind"] == "export")]
                if not candidates:
                    return {"state": "paused" if paused else "idle", "worked": False}
                # Fairness: a campaign returns to the back of the queue at every
                # checkpoint so new rechecks and exports do not wait for its end.
                job = min(candidates, key=lambda item: (item.get("last_checkpoint_at") or item["created_at"], item["id"]))
                if job["kind"] != "export":
                    try:
                        locks.enter_context(runner_lock(db_path))
                    except ValueError:
                        exports = [candidate for candidate in candidates if candidate["kind"] == "export"]
                        if not exports:
                            return {"state": "waiting", "reason": "Un autre collecteur possède la base", "worked": False}
                        job = min(exports, key=lambda item: (item["created_at"], item["id"]))
                job.update(state="running", worker=_identity(), started_at=job.get("started_at") or now(), error=None)
                _save(store, job)

            def progress(_message):
                # Source text and provider responses never become job logs.
                with store.transaction():
                    current = get_job(store, job["id"])
                    current["last_activity_at"] = now()
                    _save(store, current)

            try:
                from .collection_schedule import collection_schedule
                from .provider_lane import tick_provider_lane
                def provider_tick(owner):
                    tick_provider_lane(owner, active_job_id=job["id"], client_factory=client_factory, progress=progress)
                with collection_schedule(provider_tick, pages=8):
                    result = dispatch(store, job, client_factory, progress)
            except OperatorLimitDeferred as error:
                with store.transaction():
                    current = get_job(store, job["id"])
                    current.update(state="waiting", not_before=error.not_before,
                                   waiting_reason="Limite quotidienne atteinte ; reprise différée avec les mêmes enfants", error=None)
                    _save(store, current)
                return {"state": "waiting", "id": job["id"], "worked": True, "not_before": error.not_before}
            except KeyboardInterrupt:
                with store.transaction():
                    current = get_job(store, job["id"])
                    requested = current.get("requested_state", "running")
                    current.update(state=requested if requested in {"paused", "cancelled"} else "interrupted",
                                   error="Travail interrompu ; mêmes enfants conservés à la reprise")
                    if requested == "cancelled":
                        current["finished_at"] = now()
                    _save(store, current)
                raise
            except Exception as error:
                with store.transaction():
                    current = get_job(store, job["id"])
                    current.update(state="error", error="Échec du traitement (" + type(error).__name__ + ") ; reprendre après vérification")
                    _save(store, current)
                return {"state": "error", "id": job["id"], "worked": True, "error": current["error"]}
            with store.transaction():
                current = get_job(store, job["id"])
                state = result.get("state", "error")
                requested = current.get("requested_state", "running")
                if state in DONE:
                    current.update(state="complete" if state == "complete" else "limited", finished_at=now())
                elif requested in {"paused", "cancelled"}:
                    current["state"] = requested
                    if requested == "cancelled":
                        current["finished_at"] = now()
                elif state in {"paused", "running", "pending"}:
                    current["state"] = "queued"
                elif state == "waiting" and result.get("not_before"):
                    try:
                        retry_at = datetime.fromisoformat(result["not_before"])
                        if retry_at.tzinfo is None:
                            raise ValueError("Date sans fuseau")
                    except (TypeError, ValueError):
                        current.update(state="error", error="Date de reprise invalide ; vérifier la campagne")
                    else:
                        current.update(state="waiting", not_before=retry_at.isoformat())
                else:
                    current["state"] = state if state in {"waiting", "interrupted", "error", "stopped", "access_missing"} else "error"
                current.update(result=result, last_checkpoint_at=now(), checkpoints=current["checkpoints"] + 1)
                _save(store, current)
            return {"state": current["state"], "id": current["id"], "worked": True, "result": result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-seconds", type=int, default=5)
    parser.add_argument("--adopt-research", help="Clé metadata research explicitement choisie pour la reprise")
    args = parser.parse_args(argv)
    if not 1 <= args.poll_seconds <= 60:
        parser.error("L'intervalle doit être compris entre 1 et 60 secondes")
    if args.adopt_research:
        from .management import enqueue_existing_campaign
        with Store(args.db) as store:
            enqueue_existing_campaign(store, args.adopt_research)
    stopped = False
    def request_stop(_signum, _frame):
        nonlocal stopped
        stopped = True
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, request_stop)
    try:
        while not stopped:
            result = run_once(args.db)
            print(dumps({key: result[key] for key in ("state", "id", "worked") if key in result}), flush=True)
            if args.once:
                return 0 if result["state"] != "error" else 2
            if not result["worked"]:
                time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
