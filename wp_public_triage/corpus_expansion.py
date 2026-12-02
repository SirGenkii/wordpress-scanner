"""Élargissement fini du corpus, indépendant du seuil de dossiers d'anomalies.

Le plan conserve ses enfants SQLite avant toute collecte. Les parcours existants
gardent leurs preuves, protections, compteurs, erreurs fournisseur et réserves.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from .campaigns import campaign_configuration, run_campaign
from .business import business_configuration, is_standard_business_search, run_business
from .growth import create_growth, run_growth
from .pipeline import (AccountRateDeferred, _account_retry_available, _partial_standard_batches,
                       _validate_search_config, submit_standard_queries)
from .dataforseo import ProviderError
from .storage import BudgetExceeded, Store, dumps, fingerprint, now


POLICY = "corpus-expansion-1"
FINISHED = {"complete", "limited"}
STEP_FINISHED = FINISHED | {"not_observed"}
BUSINESS_SAMPLE_POLICY = "retrieved-business-sample-1"


def _key(plan_id):
    if not isinstance(plan_id, str) or len(plan_id) != 12 or any(c not in "0123456789abcdef" for c in plan_id):
        raise ValueError("Identifiant de plan invalide")
    return "corpus_expansion:" + plan_id


def _save(store, plan):
    plan["updated_at"] = now()
    store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (_key(plan["id"]), dumps(plan)))


def report(store, plan_id):
    row = store.one("SELECT value FROM metadata WHERE key=?", (_key(plan_id),))
    if not row:
        raise ValueError("Plan inconnu")
    return json.loads(row["value"])


def _execution_indices(plan):
    """Move only explicitly selected independent business steps forward.

    Original indices and search/growth dependencies remain stable. Plans without
    this operational amendment retain their historical order.
    """
    natural = list(range(len(plan["steps"])))
    policy = plan.get("execution_priority")
    if policy is None:
        return natural
    if not isinstance(policy, dict) or policy.get("policy") != BUSINESS_SAMPLE_POLICY:
        raise ValueError("Politique de comparaison métier invalide")
    selected = policy.get("business_step_indices")
    if (not isinstance(selected, list) or not 1 <= len(selected) <= 3
            or any(type(index) is not int or index not in natural for index in selected)
            or len(set(selected)) != len(selected)
            or any(plan["steps"][index]["kind"] != "business" for index in selected)):
        raise ValueError("La priorité exige de une à trois étapes métier indépendantes")
    return selected + [index for index in natural if index not in selected]


def prioritize_retrieved_business_steps(store, plan_id, indices, *, reason):
    """Persist a small comparison sample using existing, retrieved paid work.

    The caller holds the normal runner lock. No batch, query or budget is
    created or changed; the rest of the plan remains scheduled afterwards.
    """
    plan = report(store, plan_id)
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ValueError("Motif de comparaison métier requis, de 500 caractères au plus")
    amendment = {"policy": BUSINESS_SAMPLE_POLICY, "business_step_indices": indices,
                 "reason": reason.strip(), "amended_at": now()}
    _execution_indices({**plan, "execution_priority": amendment})
    for index in indices:
        step = plan["steps"][index]
        child = step.get("batch_id")
        if child is None:
            raise ValueError("La comparaison réutilise uniquement des enfants métier déjà préparés")
        batch = store.batch(child)
        if (batch["source"] != "business" or batch["city"].casefold() != step["city"].casefold()
                or batch["config"].get("activity", "").casefold() != step["activity"].casefold()):
            raise ValueError("L'enfant métier ne correspond pas au périmètre conservé")
        retrieved = any(json.loads(row["result_json"]).get("state") == "done"
                        for row in store.rows("SELECT result_json FROM api_calls WHERE batch_id=? "
                                              "AND operation='search_result' AND state='done'", (child,)))
        if not retrieved:
            raise ValueError("Récupérer les résultats existants avant de prioriser leur analyse")
    previous = plan.get("execution_priority")
    if previous and previous.get("policy") == BUSINESS_SAMPLE_POLICY and previous.get("business_step_indices") == indices:
        return plan
    plan["execution_priority"] = amendment
    with store.transaction():
        _save(store, plan)
    return plan


def create_plan(store, steps, *, max_api_calls=100):
    """Même configuration = même plan ; aucun quota réalloué lors d'une relance."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise ValueError("Prévoir de une à vingt étapes bornées")
    normalized, cities_seen, businesses_seen = [], set(), set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError("Étape invalide")
        if step.get("kind") == "search" and set(step) == {"kind", "cities"}:
            config = campaign_configuration(step["cities"], max_api_calls=max_api_calls)
            cities = config["cities"]
            if any(city.casefold() in cities_seen for city in cities):
                raise ValueError("Une ville ne doit être recherchée qu'une fois par plan")
            cities_seen.update(city.casefold() for city in cities)
            normalized.append({"kind": "search", "cities": cities})
        elif step.get("kind") == "business" and set(step) == {"kind", "city", "activity"}:
            config = business_configuration(step["city"], step["activity"], max_api_calls=max_api_calls)
            key = (config["city"].casefold(), config["activity"].casefold())
            if key in businesses_seen:
                raise ValueError("Une cellule activité/ville ne doit apparaître qu'une fois")
            businesses_seen.add(key)
            normalized.append({"kind": "business", "city": config["city"], "activity": config["activity"]})
        elif step.get("kind") == "grow" and set(step) in ({"kind", "parent"}, {"kind", "from_step"}):
            if "parent" in step:
                parent = store.batch(step["parent"])
                if parent["source"] not in {"dataforseo", "firecrawl", "extension", "import"}:
                    raise ValueError("Parent incompatible avec les portfolios")
                normalized.append({"kind": "grow", "parent": parent["id"]})
            else:
                source = step["from_step"]
                if type(source) is not int or not 0 <= source < index:
                    raise ValueError("La source doit être une étape précédente")
                if normalized[source]["kind"] not in {"search", "grow"}:
                    raise ValueError("Un lot d'entreprises n'est pas un portfolio d'agence")
                normalized.append({"kind": "grow", "from_step": source})
        else:
            raise ValueError("Étape inconnue ou options non autorisées")
    # Validate even a free-only plan's local API guard; global money stays .10.
    campaign_configuration(["Lyon"], max_api_calls=max_api_calls)
    plan_id = fingerprint(POLICY, normalized, max_api_calls)[:12]
    with store.transaction():
        if store.one("SELECT key FROM metadata WHERE key=?", (_key(plan_id),)):
            return plan_id
        plan = {"id": plan_id, "policy": POLICY, "created_at": now(), "state": "pending",
                "max_api_calls": max_api_calls, "max_cost_usd": "0.1",
                "baseline": {"site_ids": [r["id"] for r in store.rows("SELECT id FROM sites ORDER BY id")],
                             "observations": store.one("SELECT COUNT(*) n FROM observations")["n"],
                             "api_global": store.api_totals()},
                "steps": [{**step, "batch_id": None, "state": "pending"} for step in normalized]}
        _save(store, plan)
    return plan_id


def _child(store, plan, index):
    step = plan["steps"][index]
    request = step.get("discovery_request")
    database_request = step.get("database_request")
    if step["batch_id"]:
        if database_request is not None:
            from .database_discovery import database_discovery_configuration, validate_database_discovery_configuration
            batch = store.batch(step["batch_id"])
            if batch["source"] != "business":
                raise ValueError("La source de données doit rester un lot d'entreprises")
            config = validate_database_discovery_configuration(batch["config"])
            if step.get("database_contract") is not None and step["database_contract"] != config["database_discovery_kind"]:
                raise ValueError("Le contrat du lot ne correspond pas à la campagne enregistrée")
            expected = database_discovery_configuration(**database_request, max_api_calls=plan["max_api_calls"])
            for key in ("database_source", "database_category", "database_technology", "database_limit", "city", "activity"):
                if config.get(key) != expected.get(key):
                    raise ValueError("Le lot ne correspond pas à la source de données enregistrée")
        elif request is not None:
            from .discovery_profiles import discovery_profile_configuration
            batch = store.batch(step["batch_id"])
            if batch["source"] != "business":
                raise ValueError("L’enfant de profil doit être un lot d’entreprises")
            config = batch["config"]
            expected = discovery_profile_configuration(request, max_api_calls=plan["max_api_calls"])
            for key in ("queries", "append_city", "search_preset", "city", "activity", "country", "language", "search_mode",
                        "discovery_profile_kind", "search_profile", "profile_activity", "profile_city", "profile_query_key",
                        "direct_discovery_kind", "error_query_key", "geography_policy"):
                if config.get(key) != expected.get(key):
                    raise ValueError("L’enfant de découverte ne correspond pas au profil enregistré")
            _validate_search_config(store.batch(step["batch_id"]))
        return step["batch_id"]
    # Child creation and attachment are one SQLite transaction, before network.
    with store.transaction():
        if database_request is not None:
            from .database_discovery import database_discovery_configuration
            config = database_discovery_configuration(**database_request, max_api_calls=plan["max_api_calls"])
            batch_id = store.create_batch(config, source="business")
            step["database_contract"] = config["database_discovery_kind"]
            step["adopted_existing"] = False
        elif request is not None:
            from .discovery_profiles import discovery_profile_configuration
            config = discovery_profile_configuration(request, max_api_calls=plan["max_api_calls"])
            config.update(max_gets=300, max_seconds=600, task_seconds=20)
            batch_id = store.create_batch(config, source="business")
            step["adopted_existing"] = False
        elif step["kind"] == "search":
            wanted = {city.casefold() for city in step["cities"]}
            existing = None
            for row in store.rows("SELECT id,config_json FROM batches WHERE source='dataforseo' ORDER BY rowid DESC"):
                config = json.loads(row["config_json"])
                if config.get("campaign_kind") == "wp_discovery" and {c.casefold() for c in config["cities"]} == wanted:
                    existing = row["id"]
                    break
            config = campaign_configuration(step["cities"], max_api_calls=plan["max_api_calls"])
            config.update(max_gets=300, max_seconds=600, task_seconds=20)
            batch_id = existing or store.create_batch(config)
            step["adopted_existing"] = bool(existing)
        elif step["kind"] == "business":
            config = business_configuration(step["city"], step["activity"], max_api_calls=plan["max_api_calls"])
            existing = None
            for row in store.rows("SELECT id,city,config_json FROM batches WHERE source='business' ORDER BY rowid DESC"):
                old = json.loads(row["config_json"])
                if (row["city"].casefold() == config["city"].casefold()
                        and old.get("activity", "").casefold() == config["activity"].casefold()):
                    if (old.get("search_provider") == "firecrawl" or old.get("direct_discovery_kind") or old.get("discovery_profile_kind") or old.get("search_profile")
                            or old.get("database_discovery_kind") or old.get("database_source")
                            or old.get("search_mode") != "standard" or old.get("channel") != "business"):
                        continue
                    _validate_search_config(store.batch(row["id"]))
                    if not is_standard_business_search(old):
                        raise ValueError("Validation locale de la recherche : configuration Standard existante non reconnue")
                    existing = row["id"]
                    break
            # A keyword hint, never evidence that a result is an official site.
            config.update(queries=[f"{config['activity']} {config['city']} site officiel"],
                          business_query_policy="own-site-suffix-1", poll_seconds=60)
            batch_id = existing or store.create_batch(config, source="business")
            step["adopted_existing"] = bool(existing)
        else:
            parent = step.get("parent") or plan["steps"][step["from_step"]]["batch_id"]
            batch_id = create_growth(store, parent, entry_policy="proven_reference_urls",
                                     completion_policy="stop_at_client_quota")
            config = store.batch(batch_id)["config"]
            config.update(max_gets=300, max_seconds=600, task_seconds=20)
            store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch_id))
        step["batch_id"] = batch_id
        _save(store, plan)
    return batch_id


def submit_plan_searches(store, plan_id, *, client=None, max_submissions=18, seconds=30, progress=print):
    """Pre-submit only this plan's Standard searches, without polling or HTTP.

    The normal runner retains its children, task IDs, completion states and
    quotas. Hold the ordinary runner lock; no background worker is started.
    """
    if type(max_submissions) is not int or not 1 <= max_submissions <= 60:
        raise ValueError("De une à soixante soumissions Standard requises")
    if type(seconds) not in {int, float} or not 0 < seconds <= 60:
        raise ValueError("Durée de pré-envoi entre zéro et soixante secondes requise")
    plan = report(store, plan_id)
    result = {"plan_id": plan_id, "state": "ready", "submitted": 0, "reused": 0,
              "submissions_created": 0, "batches": [], "stop_reason": None}
    if plan["state"] == "complete":
        return result
    if client is None:
        return {**result, "state": "access_missing", "stop_reason": "Accès API manquant ; aucun pré-envoi."}
    children = []
    # Attach every paid child before any account/POST. Reject a mismatched or
    # altered adopted child before paying for another step in this invocation.
    for index, step in enumerate(plan["steps"]):
        if step["kind"] not in {"search", "business"} or step["state"] in STEP_FINISHED:
            continue
        child = _child(store, plan, index)
        batch = store.batch(child)
        config = batch["config"]
        if step.get("database_request") is not None:
            # Live database requests have no Standard task to pre-submit.
            # _child above still validates their exact durable scope.
            continue
        if step["kind"] == "search":
            compatible = (batch["source"] == "dataforseo" and config.get("campaign_kind") == "wp_discovery"
                          and {city.casefold() for city in config.get("cities", [])}
                          == {city.casefold() for city in step["cities"]})
        else:
            compatible = bool(step.get("discovery_request")) or (batch["source"] == "business" and config.get("channel") == "business"
                          and not config.get("direct_discovery_kind")
                          and batch["city"].casefold() == step["city"].casefold()
                          and config.get("activity", "").casefold() == step["activity"].casefold())
        if not compatible or config.get("search_mode") != "standard":
            raise ValueError("Enfant incompatible avec le pré-envoi du plan")
        _validate_search_config(batch)
        if batch["state"] not in FINISHED:
            children.append(child)
    started = time.monotonic()
    partial = _partial_standard_batches(store)
    children.sort(key=lambda child: child not in partial)
    before = store.one("SELECT COALESCE(MAX(id),0) AS id FROM api_calls")["id"]
    try:
        for child in children:
            created = store.one("SELECT COUNT(*) AS n FROM api_calls WHERE id>? AND operation='search_submit'", (before,))["n"]
            remaining = seconds - (time.monotonic() - started)
            if created >= max_submissions or remaining <= 0:
                result.update(state="paused", stop_reason="Borne de pré-envoi atteinte ; mêmes enfants à la reprise.")
                break
            if store.batch(child)["state"] == "provider_error" and not _account_retry_available(store, child):
                result.update(state="stopped", stop_reason="Ancien enfant en erreur fournisseur ; aucune nouvelle soumission.")
                break
            progress(f"[{plan_id}] pré-envoi Standard {child}")
            prepared = submit_standard_queries(store, child, client,
                                               max_submissions=min(3, max_submissions - created),
                                               seconds=min(30, remaining))
            result["batches"].append(prepared)
            result["reused"] += prepared["reused"]
            if prepared.get("pending_submissions"):
                result.update(state="paused", stop_reason="Borne de pré-envoi atteinte ; mêmes enfants à la reprise.")
                break
    except AccountRateDeferred as error:
        result.update(state="paused", stop_reason=str(error), retry_after_seconds=error.retry_after_seconds)
    except (BudgetExceeded, ProviderError) as error:
        result.update(state="stopped", stop_reason=str(error), indeterminate=bool(getattr(error, "indeterminate", False)))
    finally:
        calls = store.rows("SELECT state FROM api_calls WHERE id>? AND operation='search_submit'", (before,))
        result["submissions_created"] = len(calls)
        result["submitted"] = sum(call["state"] == "done" for call in calls)
        result["api_global"] = store.api_totals()
        plan["last_presubmission"] = {**result, "at": now()}
        with store.transaction():
            _save(store, plan)
    return result


def run_plan(store, plan_id, *, client=None, progress=print, stop_after_steps=None):
    if stop_after_steps is not None and (type(stop_after_steps) is not int or stop_after_steps < 1):
        raise ValueError("stop_after_steps doit être un entier positif")
    plan = report(store, plan_id)
    indices = _execution_indices(plan)
    if plan["state"] == "complete":
        return plan
    processed = 0
    try:
        for index in indices:
            step = plan["steps"][index]
            if step["state"] in STEP_FINISHED:
                continue
            if stop_after_steps is not None and processed >= stop_after_steps:
                plan.update(state="paused", stop_reason="Checkpoint demandé ; étapes et budgets conservés.")
                break
            if step["kind"] == "grow":
                parent = step.get("parent") or plan["steps"][step["from_step"]]["batch_id"]
                if parent is None or not store.one("SELECT id FROM discoveries WHERE batch_id=? LIMIT 1", (parent,)):
                    step.update(state="not_observed", checked_at=now(),
                                reason="Parent sans résultat de découverte ; aucune référence inventée ni nouvelle soumission.")
                    with store.transaction():
                        _save(store, plan)
                    processed += 1
                    continue
            if step["kind"] in {"search", "business"} and step.get("provider") != "firecrawl" and client is None:
                plan.update(state="access_missing", stop_reason="Accès API manquant ; aucune soumission effectuée.")
                break
            batch_id = _child(store, plan, index)
            plan.update(state="running", current_step=index, stop_reason=None)
            with store.transaction():
                _save(store, plan)
            progress(f"[{plan_id}] étape {index + 1}/{len(plan['steps'])} {step['kind']} {batch_id}")
            state = store.batch(batch_id)["state"]
            if state not in FINISHED | {"provider_error"} or (state == "provider_error" and _account_retry_available(store, batch_id)):
                if step["kind"] == "search":
                    run_campaign(store, batch_id, client, progress=progress)
                elif step["kind"] == "business":
                    if step.get("discovery_request", {}).get("kind") == "error_search":
                        from .error_search import run_error_search
                        run_error_search(store, batch_id, client=client, progress=progress)
                    else:
                        run_business(store, batch_id, client=client, progress=progress)
                else:
                    run_growth(store, batch_id, progress=progress)
            step["state"] = store.batch(batch_id)["state"]
            step["checked_at"] = now()
            with store.transaction():
                _save(store, plan)
            if step["state"] not in FINISHED:
                plan.update(state="paused" if step["state"] == "paused" else "stopped",
                            stop_reason="Enfant non terminé : " + step["state"])
                break
            processed += 1
        else:
            plan.update(state="complete", current_step=None, stop_reason="Toutes les étapes finies ou bornées ; couverture non exhaustive.")
    except KeyboardInterrupt:
        plan.update(state="interrupted", stop_reason="Interruption ; mêmes enfants et réservations à la reprise.")
        raise
    except Exception:
        plan.update(state="error", stop_reason="Erreur d'exécution ; enfant conservé, aucune nouvelle soumission automatique.")
        raise
    finally:
        with store.transaction():
            _save(store, plan)
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", type=Path, help="JSON : liste finie d'étapes search/grow/business")
    group.add_argument("--resume")
    parser.add_argument("--max-api-calls", type=int, default=100)
    parser.add_argument("--credentials", type=Path, default=Path(".env.local"))
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--stop-after-steps", type=int)
    args = parser.parse_args(argv)
    from contextlib import nullcontext
    from .cli import runner_lock
    from .dataforseo import DataForSEOClient, load_credentials
    try:
        if args.report and not args.resume:
            raise ValueError("--report exige --resume")
        with (nullcontext() if args.report else runner_lock(args.db)), Store(args.db, readonly=args.report) as store:
            plan_id = args.resume or create_plan(store, json.loads(args.plan.read_text()), max_api_calls=args.max_api_calls)
            print("Élargissement : " + plan_id, flush=True)
            if args.report:
                result = report(store, plan_id)
            else:
                try:
                    client = DataForSEOClient(load_credentials(args.credentials))
                except (ValueError, OSError):
                    client = None
                result = run_plan(store, plan_id, client=client, progress=lambda message: print(message, flush=True),
                                  stop_after_steps=args.stop_after_steps)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if args.report or result["state"] == "complete" else 2
    except (ValueError, OSError) as error:
        print(str(error), flush=True)
        return 2
    except KeyboardInterrupt:
        print("Interruption conservée ; reprendre avec --resume.", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
