"""One Firecrawl turn in the shared management worker."""
from __future__ import annotations

import time

from .firecrawl import FirecrawlCadenceDeferred, FirecrawlError, prepare_search
from .management import get_job
from .provider_lane import MAX_TURN_SECONDS, _record
from .provider_settings import get_limits
from .storage import BudgetExceeded


def prepare_firecrawl(store, job_id, batch, progress):
    batch_id = batch["id"]
    remaining = batch["config"]["max_seconds"] - batch["elapsed_seconds"]
    if remaining <= 0:
        raise BudgetExceeded("Durée persistante du lot atteinte avant préparation Firecrawl")

    def should_continue():
        return not get_limits(store)["paused"] and get_job(store, job_id)["requested_state"] == "running"

    started = time.monotonic()
    with store.transaction():
        store.db.execute("UPDATE batches SET active_started_at=? WHERE id=?", (time.time(), batch_id))
    try:
        _record(store, job_id, batch_id, {"phase": "preparing", "provider": "firecrawl", "worked": True})
        credits = prepare_search(store, batch, started + min(MAX_TURN_SECONDS, remaining),
                                 should_continue=should_continue)
        info = {"phase": "paused", "worked": False}
        if credits is not None:
            progress("Résultats Firecrawl conservés pour les visites publiques.")
            info = {"phase": "ready", "worked": True, **credits}
    except FirecrawlCadenceDeferred as error:
        info = {"phase": "waiting", "worked": False, "not_before": error.not_before,
                "reason": str(error), "reason_code": "firecrawl_cadence"}
    except FirecrawlError as error:
        info = {"phase": "limited" if error.kind == "quota" else "error", "worked": True,
                "reason": str(error), "reason_code": "firecrawl_" + error.kind,
                "indeterminate": error.indeterminate}
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=NULL WHERE id=?",
                             (batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    return _record(store, job_id, batch_id, {"provider": "firecrawl", **info})
