"""One finite Firecrawl API smoke test against the provider's own public docs.

Run from the repository root as `python3 -m scripts.firecrawl_docs_smoke --db ...`.
Nothing is added to the site corpus. Only counts, timing and billing evidence
are retained; returned URLs, document content and account balances are discarded.
The same database cannot run this pilot twice, even after a failed request.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import uuid

from wp_public_triage.cli import runner_lock
from wp_public_triage.firecrawl import ACCOUNT_OPERATION, FirecrawlClient, FirecrawlError
from wp_public_triage.provider_settings import (
    OperatorLimitDeferred,
    check_operator_api,
    firecrawl_credentials,
    get_limits,
)
from wp_public_triage.storage import BudgetExceeded, Store, dumps


PILOT_SOURCE = "firecrawl_docs_smoke"
MAP_OPERATION = "firecrawl_docs_map"
SCRAPE_OPERATION = "firecrawl_docs_scrape"
MAP_URL = "https://docs.firecrawl.dev/"
SCRAPE_URL = "https://docs.firecrawl.dev/features/map"
MAP_LIMIT = 10
MAX_CALLS = 3  # balance, map, scrape
MAX_SECONDS = 75
CREDITS_PER_POST = 1


def _reported_credits(response):
    # Map and Scrape do not promise a creditsUsed field in their REST contract.
    # Absence is uncertainty, never a zero-credit result.
    used = response.get("creditsUsed")
    if used is not None and (type(used) is not int or not 0 <= used <= CREDITS_PER_POST):
        raise FirecrawlError("Coût Firecrawl hors contrat", indeterminate=True)
    return used


def _map_summary(client, deadline):
    response = client._request("POST", "/v2/map", deadline, {
        "url": MAP_URL,
        "limit": MAP_LIMIT,
        "sitemap": "only",
        "includeSubdomains": False,
        "ignoreQueryParameters": True,
        "timeout": 20000,
    })
    links = response.get("links")
    if not isinstance(links, list) or len(links) > MAP_LIMIT or any(
        not isinstance(entry, dict) or not isinstance(entry.get("url"), str) for entry in links
    ):
        raise FirecrawlError("Réponse Map hors contrat", indeterminate=True)
    return {"link_count": len(links), "credits_used": _reported_credits(response)}


def _scrape_summary(client, deadline):
    response = client._request("POST", "/v2/scrape", deadline, {
        "url": SCRAPE_URL,
        "formats": ["links", "markdown"],
        "maxAge": 0,
        "storeInCache": False,
        "proxy": "basic",
        "parsers": [],
        "timeout": 20000,
    })
    data = response.get("data")
    if not isinstance(data, dict):
        raise FirecrawlError("Réponse Scrape hors contrat", indeterminate=True)
    links, markdown = data.get("links"), data.get("markdown")
    metadata = data.get("metadata")
    status = metadata.get("statusCode") if isinstance(metadata, dict) else None
    if (not isinstance(links, list) or any(not isinstance(link, str) for link in links)
            or not isinstance(markdown, str) or type(status) is not int or not 100 <= status <= 599):
        raise FirecrawlError("Réponse Scrape hors contrat", indeterminate=True)
    return {"link_count": len(links), "markdown_chars": len(markdown), "statusCode": status,
            "credits_used": _reported_credits(response)}


def _receipt(store, batch_id, operation, query, reserved, deadline, action):
    if get_limits(store)["paused"]:
        raise ValueError("Collecte suspendue par le propriétaire")
    if deadline - time.monotonic() < 1:
        raise BudgetExceeded("Durée restante du pilote insuffisante")
    with store.transaction():
        call, fresh = store.reserve_api(batch_id, operation, query, "0")
        if not fresh:
            raise ValueError("Appel déjà réservé ; aucune répétition")
        # Keep credit accounting durable before issuing the POST, including
        # a process interruption. The dollar ledger correctly reserves $0.
        result = {"cost_usd": "0", "credits_reserved": reserved, "credits_used": None}
        store.db.execute("UPDATE api_calls SET result_json=? WHERE id=?", (dumps(result), call["id"]))
    started = time.monotonic()
    try:
        value = action()
    except BaseException as error:
        result["latency_ms"] = round(1000 * (time.monotonic() - started))
        # Unknown exceptions and interrupts must not leak raw response strings.
        label = error.kind if isinstance(error, FirecrawlError) and error.kind in {
            "response", "timeout", "network", "quota", "rate", "access", "http",
        } else "interrupted" if isinstance(error, KeyboardInterrupt) else "unexpected"
        with store.transaction():
            store.finish_api(call["id"], error="Échec pilote : " + label,
                             indeterminate=bool(reserved and (not isinstance(error, FirecrawlError)
                                                              or error.indeterminate)),
                             reported_cost="0")
            store.db.execute("UPDATE api_calls SET result_json=? WHERE id=?", (dumps(result), call["id"]))
        # Print only fixed labels, never details from external data.
        if isinstance(error, KeyboardInterrupt):
            raise
        raise FirecrawlError("Échec pilote : " + label, kind=label) from None
    result.update(value)
    result["latency_ms"] = round(1000 * (time.monotonic() - started))
    store.finish_api(call["id"], result=result)
    return result


def _report(store, batch_id, *, replayed=False):
    rows = store.rows(
        "SELECT operation,query,state,result_json,error FROM api_calls WHERE batch_id=? ORDER BY id",
        (batch_id,),
    )
    calls = []
    confirmed = pending = 0
    for row in rows:
        data = json.loads(row["result_json"]) if row["result_json"] else {}
        reserved = data.get("credits_reserved", int(row["operation"] != ACCOUNT_OPERATION))
        used = data.get("credits_used")
        confirmed += used if type(used) is int else 0
        pending += reserved if used is None else 0
        calls.append({
            "operation": row["operation"], "state": row["state"],
            **({"url": row["query"]} if row["operation"] in {MAP_OPERATION, SCRAPE_OPERATION} else {}),
            **{key: data[key] for key in ("latency_ms", "link_count", "markdown_chars", "statusCode") if key in data},
            "credits_reserved": reserved, "credits_used": used,
            **({"error": row["error"]} if row["error"] else {}),
        })
    return {"batch_id": batch_id, "state": store.batch(batch_id)["state"], "replayed": replayed,
            "api_calls": len(calls), "credits_confirmed": confirmed, "credits_pending": pending,
            "calls": calls}


def run_smoke(db_path):
    path = Path(db_path).resolve(strict=True)
    with runner_lock(path), Store(path, maintenance=False) as store:
        previous = store.one("SELECT id,state FROM batches WHERE source=? ORDER BY created_at,id LIMIT 1", (PILOT_SOURCE,))
        if previous:
            # Following a kill, the lock proves no other runner still owns
            # the pilot. Existing reservations survive and are not reissued.
            if previous["state"] == "running":
                with store.transaction():
                    store.recover(previous["id"])
                    store.db.execute("UPDATE batches SET state='interrupted' WHERE id=?", (previous["id"],))
            return _report(store, previous["id"], replayed=True)

        limits = get_limits(store)
        if limits["paused"]:
            raise ValueError("Collecte suspendue par le propriétaire")
        if limits["max_api_calls_per_campaign"] < MAX_CALLS:
            raise BudgetExceeded("Trois appels disponibles sont nécessaires au pilote")
        check_operator_api(store, 0, new_call=True, calls_needed=MAX_CALLS)
        client = FirecrawlClient(firecrawl_credentials(store.path))
        seconds = min(MAX_SECONDS, limits["max_seconds_per_campaign"])
        started = time.monotonic()
        deadline = started + seconds
        # Unique group with a three-call finite allowance and no cost-policy
        # change; Store still enforces all account and operator budget guards.
        batch_id = store.create_batch({
            "city": "Documentation Firecrawl (pilote)",
            "max_cost_usd": "0.10",
            "max_api_calls": MAX_CALLS,
            "managed_campaign_id": uuid.uuid4().hex[:12],
            "managed_api_call_allowance": MAX_CALLS,
            "max_seconds": seconds,
            "pilot_credit_ceiling": 2,
            "map_limit": MAP_LIMIT,
        }, source=PILOT_SOURCE)
        with store.transaction():
            store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (time.time(), batch_id))
        state = "error"
        try:
            available = None

            def balance():
                nonlocal available
                available = client.balance(deadline)
                # Do not save provider account response or balance itself.
                return {"credits_used": 0}

            _receipt(store, batch_id, ACCOUNT_OPERATION, "docs_pilot", 0, deadline, balance)
            if available < 2:
                state = "limited"
            else:
                _receipt(store, batch_id, MAP_OPERATION, MAP_URL, CREDITS_PER_POST,
                         deadline, lambda: _map_summary(client, deadline))
                result = _receipt(store, batch_id, SCRAPE_OPERATION, SCRAPE_URL, CREDITS_PER_POST,
                                  deadline, lambda: _scrape_summary(client, deadline))
                state = "complete" if result["statusCode"] == 200 else "error"
        except KeyboardInterrupt:
            state = "interrupted"
            raise
        except (BudgetExceeded, OperatorLimitDeferred):
            state = "limited"
        except FirecrawlError as error:
            state = "limited" if error.kind in {"quota", "rate"} else "error"
        finally:
            with store.transaction():
                store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?",
                                 (state, time.monotonic() - started, batch_id))
        return _report(store, batch_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Base existante du registre, worker arrêté")
    args = parser.parse_args(argv)
    try:
        report = run_smoke(args.db)
    except KeyboardInterrupt:
        print(json.dumps({"state": "interrupted", "message": "Réservations conservées, aucun retry"}))
        return 130
    except Exception:
        # No key, account data, SQL or arbitrary remote response in CLI output.
        print(json.dumps({"state": "blocked", "message": "Pilote non lancé ou interrompu par un garde local"}))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["state"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
