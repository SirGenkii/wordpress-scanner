"""Compare two bounded Firecrawl Search profiles about its public documentation.

The ordinary web search disables highlights; the documentation-only search
enables them. This is a comparison of profiles, not an isolated parameter
effect. No result page is visited, retained or inserted in the corpus.
Run once per existing database with its collection worker stopped.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid

from scripts.firecrawl_docs_smoke import MAX_CALLS, _receipt
from wp_public_triage.cli import runner_lock
from wp_public_triage.collection import normalize_url
from wp_public_triage.firecrawl import (
    ACCOUNT_OPERATION,
    SEARCH_INTERVAL,
    SEARCH_OPERATION,
    SEARCH_PATH,
    FirecrawlClient,
    FirecrawlError,
    credit_ceiling,
)
from wp_public_triage.provider_settings import (
    OperatorLimitDeferred,
    check_operator_api,
    firecrawl_credentials,
    get_limits,
)
from wp_public_triage.storage import BudgetExceeded, Store, dumps


PILOT_SOURCE = "firecrawl_search_smoke"
QUERY = "Firecrawl Map API documentation"
DOCS_HOST = "docs.firecrawl.dev"
SEARCH_LIMIT = 5
MAX_SECONDS = 90
RESERVED_PER_SEARCH = credit_ceiling(SEARCH_LIMIT)
PROFILES = ("standard_description", "filtered_highlights")


def _payload(profile):
    if profile not in PROFILES:
        raise ValueError("Profil documentaire inconnu")
    return {
        "query": QUERY, "limit": SEARCH_LIMIT, "sources": ["web"], "country": "FR",
        "safe": True, "domainTools": False, "timeout": 20000,
        "highlights": profile == "filtered_highlights",
        **({"includeDomains": [DOCS_HOST]} if profile == "filtered_highlights" else {}),
    }


def _search_summary(client, profile, deadline):
    response = client._request("POST", SEARCH_PATH, deadline, _payload(profile))
    data = response.get("data")
    results = data.get("web") if isinstance(data, dict) else None
    used = response.get("creditsUsed")
    if (not isinstance(results, list) or len(results) > SEARCH_LIMIT
            or used is not None and (type(used) is not int or not 0 <= used <= RESERVED_PER_SEARCH)):
        raise FirecrawlError("Résultats ou coût Firecrawl hors contrat", indeterminate=True)
    unique = set()
    distinct_docs = set()
    valid_count = docs_count = descriptions = description_chars = 0
    for entry in results:
        url = entry.get("url") if isinstance(entry, dict) else None
        if not isinstance(url, str) or len(url) > 2048 or not url.startswith(("http://", "https://")):
            continue
        try:
            url = normalize_url(url)
        except (ValueError, UnicodeError):
            continue
        valid_count += 1
        unique.add(url)
        if urlsplit(url).hostname == DOCS_HOST:
            docs_count += 1
            distinct_docs.add(url)
        description = entry.get("description")
        if isinstance(description, str) and description.strip():
            descriptions += 1
            description_chars += len(description)
    # URL sets and description text are ephemeral: only these counts survive.
    return {
        "result_count": len(results), "valid_url_count": valid_count,
        "unique_urls": len(unique), "doc_results": docs_count,
        "unique_doc_urls": len(distinct_docs),
        "description_count": descriptions, "description_chars": description_chars,
        "credits_used": used,
    }


def _wait_search_cadence(store, deadline):
    # Reuse the ordinary ledger operation so the regular worker also sees our
    # timestamps. The lock prevents another local search during this wait.
    last = store.one("SELECT created_at FROM api_calls WHERE operation=? ORDER BY id DESC LIMIT 1",
                     (SEARCH_OPERATION,))
    if last is None:
        return
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(last["created_at"])).total_seconds()
    # Store timestamps have second precision; add one second conservatively.
    wait = max(0, SEARCH_INTERVAL + 1 - elapsed)
    if deadline - time.monotonic() < wait + 1:
        raise BudgetExceeded("Durée restante insuffisante pour respecter la cadence Firecrawl")
    if wait:
        time.sleep(wait)


def _report(store, batch_id, *, replayed=False):
    receipts = store.rows(
        "SELECT operation,query,state,result_json,error FROM api_calls WHERE batch_id=? ORDER BY id",
        (batch_id,),
    )
    calls = []
    confirmed = pending = 0
    query_profiles = {dumps(_payload(profile)): profile for profile in PROFILES}
    for row in receipts:
        data = json.loads(row["result_json"]) if row["result_json"] else {}
        reserved = data.get("credits_reserved", 0 if row["operation"] == ACCOUNT_OPERATION else RESERVED_PER_SEARCH)
        used = data.get("credits_used")
        confirmed += used if type(used) is int else 0
        pending += reserved if used is None else 0
        calls.append({
            "operation": row["operation"], "state": row["state"],
            **({"profile": query_profiles.get(row["query"], "unknown")} if row["operation"] == SEARCH_OPERATION else {}),
            **{key: data[key] for key in (
                "latency_ms", "result_count", "valid_url_count", "unique_urls", "doc_results",
                "unique_doc_urls", "description_count", "description_chars",
            ) if key in data},
            "credits_reserved": reserved, "credits_used": used,
            **({"error": row["error"]} if row["error"] else {}),
        })
    return {
        "batch_id": batch_id, "state": store.batch(batch_id)["state"], "replayed": replayed,
        "api_calls": len(calls), "credits_confirmed": confirmed, "credits_pending": pending, "calls": calls,
    }


def run_smoke(db_path):
    path = Path(db_path).resolve(strict=True)
    with runner_lock(path), Store(path, maintenance=False) as store:
        previous = store.one("SELECT id,state FROM batches WHERE source=? ORDER BY created_at,id LIMIT 1",
                             (PILOT_SOURCE,))
        if previous:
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
        credit_cap = len(PROFILES) * RESERVED_PER_SEARCH
        batch_id = store.create_batch({
            "city": "Recherche documentaire Firecrawl (pilote)",
            "max_cost_usd": "0.10",
            "max_api_calls": MAX_CALLS, "max_seconds": seconds,
            "managed_campaign_id": uuid.uuid4().hex[:12], "managed_api_call_allowance": MAX_CALLS,
            "pilot_credit_ceiling": credit_cap, "firecrawl_result_limit": SEARCH_LIMIT,
        }, source=PILOT_SOURCE)
        with store.transaction():
            store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?",
                             (time.time(), batch_id))
        state = "error"
        try:
            available = None

            def balance():
                nonlocal available
                available = client.balance(deadline)
                return {"credits_used": 0}

            _receipt(store, batch_id, ACCOUNT_OPERATION, "docs_search_pilot", 0, deadline, balance)
            if available < credit_cap:
                state = "limited"
            else:
                for profile in PROFILES:
                    _wait_search_cadence(store, deadline)
                    # The operation name is shared with the production cadence
                    # guard; the distinct fixed payload is the evidence key.
                    _receipt(store, batch_id, SEARCH_OPERATION, dumps(_payload(profile)), RESERVED_PER_SEARCH,
                             deadline, lambda p=profile: _search_summary(client, p, deadline))
                state = "complete"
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
        print(json.dumps({"state": "blocked", "message": "Pilote non lancé ou interrompu par un garde local"}))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["state"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
