"""One provider-only turn owned by the management orchestrator.

This module never starts a public-site collector. API reservations and result
materialization use the same parent Store while already-started HTTP children
can continue independently. No SQLite connection or campaign owner is shared
with another thread or autonomous worker.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import time

from .dataforseo import ProviderError
from .management import _jobs, _save, get_job
from .pipeline import AccountRateDeferred
from .provider_settings import OperatorLimitDeferred, get_limits
from .storage import BudgetExceeded, now


MAX_TURN_SECONDS = 30
FINISHED = {"complete", "limited", "not_observed"}


def _clock():
    return datetime.now(timezone.utc)


def _date(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _due(value):
    if not value:
        return True
    date = _date(value)
    return date is not None and date <= _clock()


def _record(store, job_id, batch_id, info):
    # A UI pause/cancel may commit while a provider call is in progress. Reload
    # its requested state instead of saving the pre-call job dictionary.
    from .management_worker import _identity
    info = {"not_before": None, **info, "updated_at": now(), "batch_id": batch_id, "worker": _identity()}
    with store.transaction():
        job = get_job(store, job_id)
        lane = dict(job.get("provider_lane") or {})
        batches = dict(lane.get("batches") or {})
        if batch_id:
            batches[batch_id] = info
        ready = set(lane.get("ready_batch_ids") or [])
        if info["phase"] == "ready" and batch_id:
            ready.add(batch_id)
        job["provider_lane"] = {**info, "batches": batches, "ready_batch_ids": sorted(ready)}
        _save(store, job)
    return info


def _next_batch(store, job, *, look_ahead=True):
    from .corpus_expansion import _child, _execution_indices, report
    from .management_worker import _new_campaign
    campaign_id = _new_campaign(store, job)
    job = get_job(store, job["id"])
    plan = report(store, campaign_id)
    ready = set((job.get("provider_lane") or {}).get("ready_batch_ids") or [])
    for index in _execution_indices(plan):
        step = plan["steps"][index]
        if step["state"] in FINISHED:
            continue
        if step["kind"] not in {"search", "business"}:
            if look_ahead and step["kind"] == "grow" and job["payload"].get("provider") == "firecrawl":
                # Each Firecrawl query is independent of the preceding portfolio visits.
                continue
            return None
        batch_id = _child(store, plan, index)
        if batch_id in ready:
            # Its receipt is durable. Foreground collection can proceed without
            # another provider request; a later source child may be prepared.
            if not look_ahead:
                return None
            continue
        batch = store.batch(batch_id)
        if batch["state"] in FINISHED:
            continue
        return batch
    return None


def _standard_pending(store, batch):
    """Rehydrate completed receipts before considering any provider request."""
    from .pipeline import _standard_reads, _store_search_items
    pending, missing = {}, []
    for query in batch["config"]["queries"]:
        call = store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='search_submit' AND query=?",
                         (batch["id"], query))
        if call is None:
            missing.append(query)
            continue
        if call["state"] != "done":
            raise ProviderError("Soumission précédente non aboutie ; aucun nouvel envoi automatique.",
                                indeterminate=call["state"] in {"running", "indeterminate"})
        task_id = json.loads(call["result_json"])["task_id"]
        completed = next((read for read in _standard_reads(store, batch["id"], task_id)
                          if read["state"] == "done" and json.loads(read["result_json"]).get("state") == "done"), None)
        if completed:
            _store_search_items(store, batch["id"], query, completed["id"], json.loads(completed["result_json"]),
                                observed_at=completed["created_at"])
        else:
            pending[task_id] = query
    return pending, missing


def _poll_standard(store, batch, client, deadline):
    from .pipeline import _api_operation, _standard_reads, _store_search_items
    pending, missing = _standard_pending(store, batch)
    if missing:
        raise ValueError("Le lot Standard doit être soumis en entier avant sa lecture")
    if not pending:
        return {"phase": "ready"}
    if store.api_totals()["calls"] + 1 + len(pending) > store.api_call_limit(batch["id"]):
        raise BudgetExceeded("Appels API insuffisants pour la disponibilité et les résultats déjà payés")
    poll = store.one("SELECT COUNT(*) n FROM api_calls WHERE batch_id=? AND operation='tasks_ready'", (batch["id"],))["n"] + 1
    _, ready = _api_operation(store, batch["id"], client, "tasks_ready", "poll-%s" % poll, deadline)
    for task_id, query in list(pending.items()):
        if task_id not in ready["task_ids"]:
            continue
        reads = _standard_reads(store, batch["id"], task_id)
        key = task_id if not reads else "%s#%s" % (task_id, len(reads) + 1)
        call_id, result = _api_operation(store, batch["id"], client, "search_result", key, deadline)
        if result.get("state") == "done":
            call = store.one("SELECT created_at FROM api_calls WHERE id=?", (call_id,))
            _store_search_items(store, batch["id"], query, call_id, result, observed_at=call["created_at"])
            del pending[task_id]
    if not pending:
        return {"phase": "ready"}
    delay = batch["config"].get("poll_seconds", 60)
    return {"phase": "waiting", "pending_tasks": len(pending),
            "not_before": (_clock() + timedelta(seconds=max(1, delay))).isoformat()}


def prepare_provider_job(store, job_id, *, client_factory, progress=lambda _: None, look_ahead=True):
    """Prepare one campaign source without collecting sites or sleeping.

    The caller owns the runner lock and invokes this outside a transaction.
    ``ready``/``not_required`` let its ordinary foreground collection continue;
    ``waiting`` carries the next legitimate Standard polling time.
    """
    if store.db.in_transaction:
        raise ValueError("La préparation API exige une transaction fermée")
    if get_limits(store)["paused"]:
        return {"phase": "paused", "worked": False}
    job = get_job(store, job_id)
    if (job["kind"] != "campaign" or job.get("requested_state") != "running"
            or job["state"] not in {"queued", "running", "waiting"} or "path_campaigns" in job
            or job["state"] == "waiting" and not _due(job.get("not_before"))):
        return {"phase": "not_required", "worked": False}
    batch = None
    try:
        batch = _next_batch(store, job, look_ahead=look_ahead)
        if batch is None:
            return {"phase": "not_required", "worked": False}
        if batch["active_started_at"] is not None:
            return {"phase": "busy", "batch_id": batch["id"], "worked": False}
        config = batch["config"]
        if config.get("search_provider") == "firecrawl":
            from .firecrawl_lane import prepare_firecrawl
            return prepare_firecrawl(store, job_id, batch, progress)
        from .pipeline import _validate_search_config
        database = bool(config.get("database_discovery_kind"))
        if not database and config.get("search_mode") != "standard":
            # Historical SERP Live batches keep their foreground connector.
            # This lane only owns dedicated database Live and SERP Standard.
            return {"phase": "not_required", "batch_id": batch["id"], "worked": False}
        if database:
            from .database_discovery import database_query_key, discover_database, validate_database_discovery_configuration
            validate_database_discovery_configuration(config)
            previous = store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=? AND query=?",
                                 (batch["id"], config["database_source"], database_query_key(config)))
            if previous is not None and previous["state"] != "done":
                raise ProviderError("Requête Live précédente non aboutie ; aucun nouvel envoi automatique.",
                                    indeterminate=previous["state"] in {"running", "indeterminate"})
            cached = previous is not None
        else:
            _validate_search_config(batch)
            pending, missing = _standard_pending(store, batch)
            if not pending and not missing:
                return _record(store, job_id, batch["id"], {"phase": "ready", "worked": True})
            current = get_job(store, job_id).get("provider_lane") or {}
            status = (current.get("batches") or {}).get(batch["id"], {})
            last_poll = store.one("SELECT created_at FROM api_calls WHERE batch_id=? AND operation='tasks_ready' ORDER BY id DESC LIMIT 1", (batch["id"],))
            due = _date(status.get("not_before"))
            if last_poll:
                recent = _date(last_poll["created_at"])
                if recent:
                    from_ledger = recent + timedelta(seconds=max(1, config.get("poll_seconds", 60)))
                    due = max(due, from_ledger) if due else from_ledger
            if not missing and due and due > _clock():
                return _record(store, job_id, batch["id"], {"phase": "waiting", "worked": False,
                    "pending_tasks": len(pending), "not_before": due.isoformat()})
            cached = False
        remaining = config["max_seconds"] - batch["elapsed_seconds"]
        if remaining <= 0:
            raise BudgetExceeded("Durée persistante du lot atteinte avant préparation API")
        client = None if cached else client_factory(store.path)
        if not database and missing:
            from .pipeline import submit_standard_queries
            _record(store, job_id, batch["id"], {"phase": "submitting", "worked": True})
            result = submit_standard_queries(store, batch["id"], client, seconds=min(MAX_TURN_SECONDS, remaining))
            if result.get("state") in {"provider_error", "limited"}:
                raise ProviderError("Lot de recherche arrêté ; aucune nouvelle soumission automatique.")
            if result.get("pending_submissions"):
                raise BudgetExceeded(result.get("stop_reason") or "Pré-envoi Standard borné")
            info = {"phase": "waiting", "worked": True,
                    "pending_tasks": len(config["queries"]),
                    "not_before": (_clock() + timedelta(seconds=max(1, config.get("poll_seconds", 60)))).isoformat()}
        else:
            _record(store, job_id, batch["id"], {"phase": "preparing" if database else "polling", "worked": True})
            started = time.monotonic()
            deadline = started + min(MAX_TURN_SECONDS, remaining)
            with store.transaction():
                store.db.execute("UPDATE batches SET active_started_at=? WHERE id=?", (time.time(), batch["id"]))
            try:
                if database:
                    discover_database(store, batch["id"], client, deadline, progress)
                    info = {"phase": "ready", "worked": True}
                else:
                    info = {**_poll_standard(store, batch, client, deadline), "worked": True}
            finally:
                with store.transaction():
                    store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=NULL WHERE id=?",
                        (batch["elapsed_seconds"] + time.monotonic() - started, batch["id"]))
        progress("Préparation API enregistrée ; les visites publiques gardent leur propre file.")
        return _record(store, job_id, batch["id"], info)
    except AccountRateDeferred as error:
        return _record(store, job_id, batch["id"] if batch else None, {
            "phase": "waiting", "worked": True,
            "not_before": (_clock() + timedelta(seconds=max(1, error.retry_after_seconds))).isoformat(),
            "reason": str(error), "reason_code": "account_cadence"})
    except OperatorLimitDeferred as error:
        return _record(store, job_id, batch["id"] if batch else None, {
            "phase": "deferred", "worked": True, "not_before": error.not_before, "reason": str(error)})
    except (BudgetExceeded, ProviderError, ValueError) as error:
        return _record(store, job_id, batch["id"] if batch else None, {
            "phase": "limited" if isinstance(error, BudgetExceeded) else "error", "worked": True,
            "reason": str(error), "indeterminate": bool(getattr(error, "indeterminate", False))})
    except Exception as error:
        if batch:
            for call in store.rows("SELECT id FROM api_calls WHERE batch_id=? AND state='running'", (batch["id"],)):
                store.finish_api(call["id"], error="Préparation interrompue ; issue non déterminée", indeterminate=True)
        return _record(store, job_id, batch["id"] if batch else None, {
            "phase": "error", "worked": True, "indeterminate": True,
            "reason": "Préparation API interrompue (%s) ; registre conservé" % type(error).__name__})


def tick_provider_lane(store, *, active_job_id, client_factory, progress=lambda _: None):
    """Give one other due queued/waiting campaign a provider-only turn."""
    if store.db.in_transaction:
        raise ValueError("Le tour API exige une transaction fermée")
    if get_limits(store)["paused"]:
        return {"phase": "paused", "worked": False}
    candidates = [job for job in _jobs(store) if job["id"] != active_job_id
                  and job["kind"] == "campaign" and job["state"] in {"queued", "waiting"}
                  and job.get("requested_state") == "running" and "path_campaigns" not in job
                  and _due(job.get("not_before"))]
    candidates.sort(key=lambda job: ((job.get("provider_lane") or {}).get("updated_at") or job["created_at"], job["id"]))
    for job in candidates:
        lane = job.get("provider_lane") or {}
        if lane.get("phase") in {"waiting", "deferred"} and not _due(lane.get("not_before")):
            continue
        result = prepare_provider_job(store, job["id"], client_factory=client_factory, progress=progress)
        if result.get("phase") not in {"not_required", "busy"}:
            return {**result, "job_id": job["id"]}
    return {"phase": "idle", "worked": False}
