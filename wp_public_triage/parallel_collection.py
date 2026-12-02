"""Bounded page downloads owned by one batch orchestrator.

Only short request reservations are written by child processes. Task ownership,
observations, analysis and link attribution stay on the caller's Store/thread.
"""
from __future__ import annotations

import time

from .collection import host_key
from .storage import BudgetExceeded, now


def public_concurrency(store):
    from .provider_settings import get_limits
    value = get_limits(store).get("public_http_concurrency", 1)
    return value if type(value) is int and 1 <= value <= 4 else 1


def run_pending_pages(store, batch, *, deadline, progress, cached_page, completed,
                      concurrency, stop_after=None, should_skip=None, start=None,
                      before_select=None, reservation_factory=None):
    """Download independent hosts concurrently and persist each result in order.

    ``completed(task, page)`` owns observations and any newly published links.
    Admission respects stop_after, attempt counts, refusals/cache and shared GET
    reservations. Every child is cancelled/joined before this function exits.
    """
    if type(concurrency) is not int or not 1 <= concurrency <= 4:
        raise ValueError("Le nombre de visites simultanées doit être compris entre 1 et 4")
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    if start is None:
        from .collection import start_collection
        start = start_collection
    from .pipeline import RequestReservation
    reservation_factory = reservation_factory or RequestReservation
    batch_id, config = batch["id"], batch["config"]
    active, allocations, processed = {}, {}, 0

    def finish(task, page):
        nonlocal processed
        completed(task, page)
        processed += 1

    try:
        while True:
            # Read completed pipes before filling more slots. Analyses may add
            # links on this parent connection; workers never inspect task state.
            for task_id, (task, handle) in list(active.items()):
                page = handle.poll(0)
                if page is not None:
                    handle.close()
                    del active[task_id]
                    del allocations[task_id]
                    finish(task, page)

            if stop_after is not None and processed >= stop_after and not active:
                return processed
            if time.monotonic() >= deadline:
                raise BudgetExceeded("Durée totale du lot atteinte")

            budget_blocked = False
            while len(active) < concurrency and (stop_after is None or processed + len(active) < stop_after):
                if time.monotonic() >= deadline:
                    raise BudgetExceeded("Durée totale du lot atteinte")
                if before_select is not None:
                    before_select()
                occupied = {host_key(task["url"]) for task, _ in active.values()}
                tasks = store.rows("""SELECT * FROM tasks WHERE batch_id=? AND state='pending'
                                      ORDER BY priority,id LIMIT 1000""", (batch_id,))
                task = next((row for row in tasks if host_key(row["url"]) not in occupied), None)
                if task is None:
                    break
                if should_skip is not None and should_skip(task):
                    continue
                if task["attempts"] >= 2:
                    with store.transaction():
                        store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?",
                                         (now(), task["id"]))
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BudgetExceeded("Durée totale du lot atteinte")
                page = cached_page(task)
                # Reserve an admission window before the child has even begun
                # its first HTTP reservation. Otherwise four freshly forked
                # children could all consume attempts against one remaining GET.
                # These credits are not ledger rows: only actual attempts spend
                # quota, and unused credits disappear when their child finishes.
                # One SQL snapshot for total and per-task usage: independent
                # counts could race with a child's reservation between reads.
                reserved = {row["task_id"]: row["n"] for row in store.rows(
                    "SELECT task_id,COUNT(*) n FROM http_calls WHERE batch_id=? GROUP BY task_id", (batch_id,))}
                outstanding = sum(max(0, maximum - (reserved.get(task_id, 0) - baseline))
                                  for task_id, (maximum, baseline) in allocations.items())
                available = config["max_gets"] - sum(reserved.values()) - outstanding
                if page is None and available <= 0:
                    budget_blocked = True
                    break
                with store.transaction():
                    changed = store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=? AND state='pending'",
                                               (now(), task["id"]))
                if changed.rowcount != 1:
                    continue
                progress("[%s] %s %s" % (batch_id, task["kind"], task["url"]))
                if page is not None:
                    finish(task, page)
                    continue
                # No database transaction/connection is passed to forked code.
                # The persistent hook opens a fresh connection per reservation.
                if store.db.in_transaction:
                    raise ValueError("Une collecte ne peut pas démarrer dans une transaction ouverte")
                maximum = min(18, available)
                baseline = reserved.get(task["id"], 0)
                handle = start(task["url"], seconds=min(config["task_seconds"], max(.001, deadline - time.monotonic())),
                               max_requests=maximum,
                               before_request=reservation_factory(str(store.path.resolve()), batch_id, task["id"]))
                active[task["id"]] = (task, handle)
                allocations[task["id"]] = (maximum, baseline)

            if not active:
                if budget_blocked:
                    raise BudgetExceeded("Budget GET du lot atteint")
                return processed
            # Network children keep downloading while the same owner prepares
            # one provider request. No second pool or database writer is added.
            from .collection_schedule import background_checkpoint
            background_checkpoint(store, deadline=deadline)
            # A short bounded wait avoids a busy loop and remains interruptible.
            # Poll every pipe next round so a slower first host cannot hide a
            # result already available on another pipe.
            time.sleep(min(.02, max(0, deadline - time.monotonic())))
    finally:
        for _task, handle in active.values():
            handle.close()
