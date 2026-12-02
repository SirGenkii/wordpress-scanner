"""A resumable, explicitly bounded search plan for WordPress anomaly dossiers.

Manifests live in metadata, not discovery batches. Every child is committed with
its parent pointer before collection; resuming never allocates a replacement
budget. The shared API ledger and the existing public collectors remain in charge.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import time
import uuid

from .campaigns import campaign_configuration, run_campaign
from .collection import collect_page
from .dataforseo import DataForSEOClient, ProviderError, load_credentials
from .growth import create_growth, run_growth
from .paths import DEFAULT_PAGES_PER_SITE, MAX_PAGES_PER_SITE
from .storage import DEFAULT_CAMPAIGN_API_CALLS, HARD_CAP, HARD_MAX_API_CALLS, BudgetExceeded, Store, dumps, now, usd


POLICY = "wordpress-anomaly-hunt-1"
DEFAULT_CITIES = ("Bordeaux", "Toulouse", "Nantes", "Rennes", "Montpellier", "Marseille",
                  "Lille", "Strasbourg", "Dijon", "Tours", "Rouen", "Brest",
                  "Nice", "Orléans", "Limoges", "Caen", "Reims", "Poitiers")
FINAL_STATES = {"target_reached", "api_unavailable", "api_call_limit", "budget_limited", "plan_exhausted", "duration_limited"}


def _key(hunt_id):
    if not isinstance(hunt_id, str) or len(hunt_id) != 12 or any(c not in "0123456789abcdef" for c in hunt_id):
        raise ValueError("Identifiant de chasse invalide")
    return "hunt:" + hunt_id


def _save(store, value):
    value["updated_at"] = now()
    with store.transaction():
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (_key(value["id"]), dumps(value)))


def _load(store, hunt_id):
    row = store.one("SELECT value FROM metadata WHERE key=?", (_key(hunt_id),))
    if not row:
        raise ValueError("Chasse inconnue")
    value = json.loads(row["value"])
    if value.get("policy") != POLICY:
        raise ValueError("Politique de chasse non reconnue")
    for index, source in enumerate(value.get("growth_sources", [])):
        source.setdefault("source_id", "source-" + str(index))
    value.setdefault("remaining_error_queries", [])
    value.setdefault("api_state", None)
    if ("prioritize_agency_sources" in value["config"]
            and type(value["config"]["prioritize_agency_sources"]) is not bool):
        raise ValueError("La priorité des sources d'agences doit être booléenne")
    _api_limit(value)
    _path_expansion_config(value)
    _business_schedule(value)
    return value


def _api_limit(value):
    limit = value["config"].get("max_api_calls", DEFAULT_CAMPAIGN_API_CALLS)
    if type(limit) is not int or not 1 <= limit <= HARD_MAX_API_CALLS:
        raise ValueError("Limite technique API du plan invalide")
    return limit


def _path_expansion_config(value):
    config = value["config"].get("path_expansion")
    if config is None:
        return None
    if (not isinstance(config, dict) or config.get("owner") != "hunt:" + value["id"]
            or type(config.get("max_batches")) is not int or not 1 <= config["max_batches"] <= 400
            or type(config.get("pages_per_site")) is not int or not 1 <= config["pages_per_site"] <= MAX_PAGES_PER_SITE
            or type(value.get("path_expansion_batches_created")) is not int
            or value["path_expansion_batches_created"] < 0):
        raise ValueError("Configuration de l'extension de liens publics invalide")
    return config


def _business_key(cell):
    return cell["city"].casefold(), cell["activity"].casefold()


def _business_schedule(value):
    cells = value["config"].get("business_cells")
    if cells is None:
        return None
    cadence = value["config"].get("business_interleave_every")
    remaining = value.get("remaining_business_cells")
    due = value.get("next_business_due_expansion_count")
    if (not isinstance(cells, list) or not 1 <= len(cells) <= 20
            or any(not isinstance(cell, dict) or set(cell) != {"city", "activity"}
                   or any(not isinstance(cell[key], str) or not cell[key].strip() for key in ("city", "activity"))
                   for cell in cells)
            or len({_business_key(cell) for cell in cells}) != len(cells)
            or type(cadence) is not int or not 1 <= cadence <= 400
            or type(due) is not int or due < 0
            or not isinstance(remaining, list)
            or any(cell not in cells for cell in remaining)
            or len({_business_key(cell) for cell in remaining}) != len(remaining)):
        raise ValueError("Plan de recherches directes d'entreprises invalide")
    return {"cells": cells, "remaining": remaining, "interleave_every": cadence, "next_due": due}


def create_hunt(store, *, growth_parents=(), cities=DEFAULT_CITIES, target=50,
                growth_rounds_per_source=3, pages_per_site=3, max_check_campaigns=50,
                max_seconds=86400, error_queries=("critical_fr", "database_en", "fatal_wp")):
    """Authorize one finite plan; this function performs no network operation.

    New child budgets are part of this explicit plan, never a side effect of a
    resume. Cities are data, not extra providers or arbitrary search operators.
    """
    for name, value, maximum in (("target", target, 50), ("growth_rounds_per_source", growth_rounds_per_source, 3),
                                  ("pages_per_site", pages_per_site, MAX_PAGES_PER_SITE), ("max_check_campaigns", max_check_campaigns, 50),
                                  ("max_seconds", max_seconds, 86400)):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{name} doit être compris entre 1 et {maximum}")
    if not isinstance(cities, (list, tuple)) or len(cities) > 30:
        raise ValueError("Choisir au plus 30 villes françaises")
    normalized = []
    for city in cities:
        city = campaign_configuration([city])["cities"][0]
        if city.casefold() not in {c.casefold() for c in normalized}:
            normalized.append(city)
    sources = []
    for parent_id in dict.fromkeys(growth_parents):
        parent = store.batch(parent_id)
        if parent["source"] not in {"dataforseo", "extension", "import"}:
            raise ValueError("Parent de croissance incompatible")
        sources.append({"source_id": "source-" + str(len(sources)), "parent_batch_id": parent_id, "rounds_left": growth_rounds_per_source})
        # A discovery already represented by a growth source is not purchased
        # again merely because its cities also occur in this plan's defaults.
        covered = parent["config"].get("cities", [])
        normalized = [city for city in normalized if city.casefold() not in {c.casefold() for c in covered}]
    if len(sources) > 30:
        raise ValueError("Choisir au plus 30 sources de croissance")
    from .error_search import QUERIES
    if not isinstance(error_queries, (list, tuple)) or any(key not in QUERIES for key in error_queries):
        raise ValueError("Choisir uniquement des requêtes publiques d'erreur fixes")
    value = {"id": uuid.uuid4().hex[:12], "policy": POLICY, "created_at": now(), "state": "pending",
             "config": {"target": target, "growth_rounds_per_source": growth_rounds_per_source,
                        "pages_per_site": pages_per_site, "max_check_campaigns": max_check_campaigns,
                        "max_seconds": max_seconds, "max_api_calls": DEFAULT_CAMPAIGN_API_CALLS,
                        "max_cost_usd": usd(HARD_CAP), "max_sites_per_check_campaign": 100,
                        "max_cities_per_search": 3},
             "remaining_cities": normalized, "remaining_error_queries": list(dict.fromkeys(error_queries)),
             "growth_sources": sources, "api_state": None,
             "current": None, "actions": [], "check_campaigns_created": 0,
             "elapsed_seconds": 0, "active_started_at": None, "stop_reason": None}
    _save(store, value)
    return value["id"]


def _inventory(store):
    from .anomaly_campaign import wordpress_anomaly_report
    return wordpress_anomaly_report(store)


def _cache_inventory(value, inventory, *, publisher=None, progress=print):
    value["last_inventory_summary"] = inventory["summary"]
    value["last_inventory_site_ids"] = sorted({site_id for dossier in inventory["sites"] for site_id in dossier.get("site_ids", [])})
    value["last_inventory_at"] = now()
    if publisher is not None:
        try:
            publisher(inventory)
        except OSError as error:
            value["last_inventory_export"] = {"state": "failed", "at": now(), "error": str(error)}
            progress("Export du rapport impossible ; collecte poursuivie et nouvel essai au prochain checkpoint : " + str(error))
        else:
            value["last_inventory_export"] = {"state": "done", "at": now()}


def prepare_cached_qualifications(store):
    """Bring missing current-version analyses up to date, without collection."""
    from .qualification import qualify_batch
    from .technology import ANALYZER_VERSION
    from .front import analyze_front_batch, analyze_site_page_fronts
    from .browsing import analyze_browser_batch
    from .source_triage import prepare_source_analyses
    from .link_policy import prepare_link_policy_assessments
    results = []
    for row in store.rows("SELECT DISTINCT t.batch_id FROM tasks t JOIN observations o ON o.task_id=t.id LEFT JOIN technical_analyses a ON a.observation_id=o.id AND a.analyzer_version=? WHERE t.kind='client' AND a.id IS NULL ORDER BY t.batch_id", (ANALYZER_VERSION,)):
        results.append(qualify_batch(store, row["batch_id"]))
    client_front = analyze_front_batch(store)
    site_front = analyze_site_page_fronts(store)
    browser = analyze_browser_batch(store)
    sources = prepare_source_analyses(store)
    link_policy = prepare_link_policy_assessments(store)
    return {"analyzer_version": ANALYZER_VERSION, "batches": len(results),
            "analyses_created": sum(r["analyses_created"] for r in results), "network_calls": 0,
            "client_front": client_front, "site_page_front": site_front, "browser": browser,
            "source_pages": sources, "link_policy": link_policy}


def add_error_queries(store, hunt_id, query_keys=("critical_fr", "database_en", "fatal_wp")):
    """Explicitly amend an existing plan, without resetting any child or ledger."""
    from .error_search import QUERIES
    if not isinstance(query_keys, (list, tuple)) or any(key not in QUERIES for key in query_keys):
        raise ValueError("Choisir des requêtes publiques d'erreur fixes")
    value = _load(store, hunt_id)
    completed = {action.get("query_key") for action in value["actions"] if action["kind"] == "error_search"}
    current = value.get("current") or {}
    planned = set(value["remaining_error_queries"]) | completed | {current.get("query_key")}
    added = [key for key in dict.fromkeys(query_keys) if key not in planned]
    value["remaining_error_queries"].extend(added)
    if added:
        value.setdefault("plan_amendments", []).append({"at": now(), "kind": "fixed_public_error_queries", "query_keys": added})
        if value["state"] == "plan_exhausted":
            value["state"] = "paused"
    _save(store, value)
    return added


def _growth_lineage(store, parent_id):
    """Exact batch ancestry only; no hostname or agency-name inference."""
    lineage = set()
    while parent_id and parent_id not in lineage:
        lineage.add(parent_id)
        parent_id = store.batch(parent_id)["config"].get("parent_batch_id")
    return lineage


def add_growth_sources(store, hunt_id, parents):
    """Append explicitly requested source families, retaining all current quotas.

    A source already advanced to a growth child still represents its original
    discovery parent. Repeating either ancestor or descendant cannot create a
    fresh source and reset that family's remaining rounds.
    """
    if (not isinstance(parents, (list, tuple)) or not 1 <= len(parents) <= 30
            or any(not isinstance(parent_id, str) or not parent_id for parent_id in parents)):
        raise ValueError("Choisir de 1 à 30 lots parents de croissance")
    with store.transaction():
        value = _load(store, hunt_id)
        # Validate the entire amendment before recording any part of it.
        requested = []
        for parent_id in dict.fromkeys(parents):
            parent = store.batch(parent_id)
            if parent["source"] not in {"dataforseo", "extension", "import"}:
                raise ValueError("Parent de croissance incompatible")
            requested.append((parent_id, _growth_lineage(store, parent_id)))
        represented = [_growth_lineage(store, source["parent_batch_id"]) for source in value["growth_sources"]]
        added = []
        for parent_id, lineage in requested:
            if any(lineage & existing for existing in represented):
                continue
            added.append(parent_id)
            represented.append(lineage)
        if len(value["growth_sources"]) + len(added) > 30:
            raise ValueError("Le plan accepte au plus 30 sources de croissance au total")
        if added:
            value["growth_sources"].extend({"source_id": "amended-" + uuid.uuid4().hex[:12],
                                            "parent_batch_id": parent_id,
                                            "rounds_left": value["config"]["growth_rounds_per_source"]}
                                           for parent_id in added)
            value.setdefault("plan_amendments", []).append({"at": now(), "kind": "growth_sources", "parent_batch_ids": added})
            if value["state"] == "plan_exhausted":
                value["state"] = "paused"
            _save(store, value)
        return added


def prioritize_error_queries(store, hunt_id):
    """Put planned errors after WP checks, retaining the current child and quotas."""
    value = _load(store, hunt_id)
    if value["config"].get("prioritize_error_queries"):
        return False
    value["config"]["prioritize_error_queries"] = True
    value.setdefault("plan_amendments", []).append({"at": now(), "kind": "prioritize_planned_error_queries"})
    _save(store, value)
    return True


def prioritize_agency_sources(store, hunt_id):
    """Prioritize existing agency work, preserving the current child and quotas."""
    value = _load(store, hunt_id)
    if value["config"].get("prioritize_agency_sources"):
        return False
    value["config"]["prioritize_agency_sources"] = True
    value.setdefault("plan_amendments", []).append({"at": now(), "kind": "prioritize_planned_agency_sources"})
    _save(store, value)
    return True


def amend_api_call_limit(store, hunt_id, max_api_calls, *, reason):
    """Explicitly raise this plan's technical guard, retaining every ledger.

    Existing batches keep their stored limits. Only newly created API children
    inherit the amended plan limit; the financial ceiling is never amended.
    """
    value = _load(store, hunt_id)
    old = _api_limit(value)
    if type(max_api_calls) is not int or not old <= max_api_calls <= HARD_MAX_API_CALLS:
        raise ValueError(f"Indiquer une limite technique entre {old} et {HARD_MAX_API_CALLS}")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
        raise ValueError("Motif explicite de continuation requis")
    if max_api_calls == old:
        return False
    value["config"]["max_api_calls"] = max_api_calls
    value.setdefault("plan_amendments", []).append({"at": now(), "kind": "raise_api_call_limit",
        "from": old, "to": max_api_calls, "reason": reason.strip(), "api_global": store.api_totals()})
    # Raising a local call guard does not cure a real provider failure or permit
    # more spending. Only its own previous stop can be cleared by this amendment.
    if value.get("api_state") == "api_call_limit":
        value["api_state"] = None
        value["stop_reason"] = None
    if value["state"] == "api_call_limit":
        value["state"] = "interrupted"
        value["stop_reason"] = None
    _save(store, value)
    return True


def enable_path_expansion(store, hunt_id, *, max_batches=400, pages_per_site=DEFAULT_PAGES_PER_SITE):
    """Explicitly add a finite second pass, never replacing existing quotas."""
    if type(max_batches) is not int or not 1 <= max_batches <= 400:
        raise ValueError("De 1 à 400 sous-lots d'extension requis")
    if type(pages_per_site) is not int or not 1 <= pages_per_site <= MAX_PAGES_PER_SITE:
        raise ValueError(f"De 1 à {MAX_PAGES_PER_SITE} nouvelles pages publiées par site requises")
    value = _load(store, hunt_id)
    config = {"owner": "hunt:" + hunt_id, "max_batches": max_batches, "pages_per_site": pages_per_site}
    existing = _path_expansion_config(value)
    if existing is not None:
        if existing != config:
            raise ValueError("L'extension est déjà engagée avec ses propres plafonds")
        return False
    value["config"]["path_expansion"] = config
    value["path_expansion_batches_created"] = 0
    value.setdefault("plan_amendments", []).append({"at": now(), "kind": "enable_published_path_expansion", **config})
    if value["state"] == "plan_exhausted":
        value.update(state="interrupted", stop_reason=None)
    _save(store, value)
    return True


def amend_business_cells(store, hunt_id, cells, *, interleave_every=5):
    """Add finite direct-business scopes without fabricating agency relations."""
    from .business import business_configuration
    if not isinstance(cells, (list, tuple)) or not 1 <= len(cells) <= 20:
        raise ValueError("Indiquer de 1 à 20 cellules ville/activité")
    if type(interleave_every) is not int or not 1 <= interleave_every <= 400:
        raise ValueError("Cadence entre 1 et 400 nouveaux sous-lots d'extension requise")
    value = _load(store, hunt_id)
    schedule = _business_schedule(value)
    if schedule and schedule["interleave_every"] != interleave_every:
        raise ValueError("La cadence engagée des recherches d'entreprises est conservée")
    normalized = []
    for cell in cells:
        if isinstance(cell, (list, tuple)) and len(cell) == 2:
            cell = dict(zip(("city", "activity"), cell))
        if (not isinstance(cell, dict) or set(cell) != {"city", "activity"}
                or any(not isinstance(cell[key], str) for key in ("city", "activity"))):
            raise ValueError("Chaque cellule doit fournir une ville et une activité en texte")
        config = business_configuration(cell["city"].strip(), cell["activity"].strip(),
                                        value["config"]["max_cost_usd"], max_api_calls=_api_limit(value))
        try:
            DataForSEOClient._search_payload(config["queries"][0], config["city"], "France", "fr")
        except ProviderError as error:
            raise ValueError("Validation locale de la recherche d'entreprises : " + str(error)) from None
        item = {"city": config["city"], "activity": config["activity"]}
        if _business_key(item) not in {_business_key(known) for known in normalized}:
            normalized.append(item)
    known = schedule["cells"] if schedule else []
    added = [cell for cell in normalized if _business_key(cell) not in {_business_key(item) for item in known}]
    if len(known) + len(added) > 20:
        raise ValueError("Au plus 20 cellules distinctes dans la même chasse")
    if not added:
        return []
    if schedule is None:
        value["config"]["business_cells"] = []
        value["config"]["business_interleave_every"] = interleave_every
        value["remaining_business_cells"] = []
        value["next_business_due_expansion_count"] = value.get("path_expansion_batches_created", 0)
    value["config"]["business_cells"].extend(added)
    value["remaining_business_cells"].extend(added)
    value.setdefault("plan_amendments", []).append({"at": now(), "kind": "add_direct_business_cells",
        "cells": added, "interleave_every": interleave_every,
        "next_due_expansion_count": value["next_business_due_expansion_count"]})
    if value["state"] == "plan_exhausted":
        value.update(state="interrupted", stop_reason=None)
    _save(store, value)
    return added


def _business_api_blocker(store, value):
    if value.get("api_state"):
        return value["api_state"]
    totals = store.api_totals()
    if totals["committed_microusd"] + 600 > HARD_CAP:
        return "budget_limited"
    if totals["calls"] + 4 > _api_limit(value):
        return "api_call_limit"
    return None


def _begin_business_cell(store, value, *, force=False):
    schedule = _business_schedule(value)
    expansions = value.get("path_expansion_batches_created", 0)
    if (not schedule or not schedule["remaining"]
            or (not force and expansions < schedule["next_due"])
            or _business_api_blocker(store, value)):
        return False
    from .business import business_configuration
    cell = schedule["remaining"][0]
    config = business_configuration(cell["city"], cell["activity"], value["config"]["max_cost_usd"],
                                    max_api_calls=_api_limit(value))
    existing = None
    for row in store.rows("SELECT id,config_json FROM batches WHERE source='business' ORDER BY rowid DESC"):
        previous = json.loads(row["config_json"])
        if (previous.get("channel") == "business" and previous.get("search_mode") == "standard"
                and not previous.get("direct_discovery_kind")
                and previous.get("city") == config["city"] and previous.get("activity") == config["activity"]
                and previous.get("queries") == config["queries"]):
            existing = row["id"]
            break
    child = existing or store.create_batch(config, source="business")
    value["remaining_business_cells"] = schedule["remaining"][1:]
    value["next_business_due_expansion_count"] = expansions + schedule["interleave_every"]
    value["current"] = {"kind": "business_search", "id": child, "cell": cell,
                        "adopted_existing": existing is not None}
    _save(store, value)
    return True


def hunt_report(store, hunt_id):
    """Read exact child pointers, progress and source evidence without I/O."""
    value = _load(store, hunt_id)
    inventory = _inventory(store)
    return {**value, "qualified": inventory["summary"], "sites": inventory["sites"],
            "api_global": store.api_totals(),
            "limitations": ["L'objectif n'est pas une promesse de rendement : seules les anomalies avec preuve WordPress sont comptées.",
                            "Un état API indisponible, une limite technique et un plan épuisé sont des arrêts distincts.",
                            "Les refus, inconnus, notes seules et anciennes références 404 ne gonflent pas le compteur."]}


def _begin_error_query(store, value):
    """Commit one planned query, adopting its existing batch without new quotas."""
    from .error_search import create_error_search
    key = value["remaining_error_queries"][0]
    child = create_error_search(store, key, max_api_calls=_api_limit(value))
    value["remaining_error_queries"] = value["remaining_error_queries"][1:]
    value["current"] = {"kind": "error_search", "id": child, "query_key": key}
    _save(store, value)


def _begin_growth_source(store, value):
    source = next((s for s in value["growth_sources"] if s["rounds_left"] > 0), None)
    if source is None:
        return False
    child = create_growth(store, source["parent_batch_id"], entry_policy="proven_reference_urls",
                          completion_policy="stop_at_client_quota", client_quota=40)
    value["current"] = {"kind": "grow", "id": child, "source_id": source["source_id"], "source_parent_id": source["parent_batch_id"]}
    _save(store, value)
    return True


def _begin_agency_search(store, value):
    """Use the existing city queue and adoption rules, never a replacement quota."""
    if not value["remaining_cities"]:
        value.update(state="plan_exhausted", stop_reason="Toutes les sources, requêtes et villes du plan borné ont été traitées ; objectif non garanti.")
        return
    wanted = value["remaining_cities"][:3]
    wanted_set = {city.casefold() for city in wanted}
    for existing in store.rows("SELECT id,state,config_json FROM batches WHERE source='dataforseo' ORDER BY rowid DESC"):
        config = json.loads(existing["config_json"])
        if (config.get("campaign_kind") == "wp_discovery" and existing["state"] != "provider_error"
                and {city.casefold() for city in config.get("cities", [])} == wanted_set):
            value["remaining_cities"] = value["remaining_cities"][len(wanted):]
            value["current"] = {"kind": "search", "id": existing["id"], "cities": wanted, "adopted_existing": True}
            _save(store, value)
            return
    totals = store.api_totals()
    api_limit = _api_limit(value)
    remaining_calls = api_limit - totals["calls"]
    remaining_money = HARD_CAP - totals["committed_microusd"]
    # Account + one ready poll + submit/read per city. Further polls remain
    # controlled by the existing ledger; this is a minimum useful reservation.
    count = min(3, len(value["remaining_cities"]), max(0, (remaining_calls - 2) // 2), max(0, remaining_money // 600))
    if count < 1:
        financial = remaining_money < 600
        value.update(state="budget_limited" if financial else "api_call_limit",
                     api_state="budget_limited" if financial else "api_call_limit",
                     stop_reason="Plafond financier global atteint ou insuffisant pour une recherche." if financial
                     else "Limite technique globale insuffisante pour soumettre et récupérer une recherche ; API non déclarée en panne.")
        return
    cities = value["remaining_cities"][:count]
    child = store.create_batch(campaign_configuration(cities, value["config"]["max_cost_usd"], max_api_calls=api_limit))
    value["remaining_cities"] = value["remaining_cities"][count:]
    value["current"] = {"kind": "search", "id": child, "cities": cities}
    _save(store, value)


def _begin_next(store, value, inventory):
    """Create a child and its manifest pointer in one transaction."""
    from .anomaly_campaign import create_anomaly_campaign
    unchecked = inventory.get("unchecked_wordpress_site_ids", [])
    if unchecked and value["check_campaigns_created"] < value["config"]["max_check_campaigns"]:
        child = create_anomaly_campaign(store, site_ids=unchecked[:100], limit=100,
                                       pages_per_site=value["config"]["pages_per_site"])
        value["check_campaigns_created"] += 1
        value["current"] = {"kind": "check", "id": child}
        _save(store, value)
        return
    if unchecked:
        value.update(state="plan_exhausted", stop_reason="Plafond explicite des campagnes de contrôle atteint ; sites non contrôlés conservés.")
        return
    totals = store.api_totals()
    api_limit = _api_limit(value)
    from .error_search import error_search_cost_microusd
    error_cost = error_search_cost_microusd(value["remaining_error_queries"][0]) if value.get("remaining_error_queries") else 0
    priority_ready = (value["config"].get("prioritize_error_queries")
                      and value.get("remaining_error_queries") and not value.get("api_state")
                      and totals["calls"] + 4 <= api_limit
                      and totals["committed_microusd"] + error_cost <= HARD_CAP)
    if priority_ready:
        _begin_error_query(store, value)
        return
    if value["config"].get("prioritize_agency_sources"):
        if _begin_growth_source(store, value):
            return
        if (value["remaining_cities"] and not value.get("api_state")
                and totals["calls"] + 4 <= api_limit
                and totals["committed_microusd"] + 600 <= HARD_CAP):
            _begin_agency_search(store, value)
            return
    if _begin_business_cell(store, value):
        return
    expansion = _path_expansion_config(value)
    if expansion and value["path_expansion_batches_created"] < expansion["max_batches"]:
        from .path_expansion import NoExpansionCandidates, create_path_expansion
        previous = {row['id'] for row in store.rows("SELECT id FROM batches WHERE source='path_check' AND json_extract(config_json,'$.expansion_owner')=?", (expansion['owner'],))}
        try:
            child = create_path_expansion(store, owner=expansion["owner"], limit=10,
                                          pages_per_site=expansion["pages_per_site"], inventory=inventory)
        except NoExpansionCandidates:
            pass
        else:
            if child not in previous:
                value["path_expansion_batches_created"] += 1
            value["current"] = {"kind": "expand", "id": child}
            _save(store, value)
            return
    # Without authorised expansion work, the cadence must not strand the
    # remaining cells waiting for expansion children that cannot be created.
    if _begin_business_cell(store, value, force=True):
        return
    if _begin_growth_source(store, value):
        return
    schedule = _business_schedule(value)
    if schedule and schedule["remaining"] and not value.get("api_state"):
        blocker = _business_api_blocker(store, value)
        if blocker:
            value["api_state"] = blocker
            value["stop_reason"] = ("Budget global insuffisant pour une recherche directe d'entreprises."
                                    if blocker == "budget_limited" else
                                    "Appels globaux insuffisants pour soumettre et récupérer une recherche directe d'entreprises ; API non déclarée en panne.")
    if value.get("api_state"):
        value["state"] = value["api_state"]
        if not value.get("stop_reason"):
            value["stop_reason"] = "Nouveaux appels bloqués après l'arrêt API ; travail gratuit disponible terminé."
        return
    if value.get("remaining_error_queries"):
        totals = store.api_totals()
        if totals["committed_microusd"] + error_cost > HARD_CAP:
            value.update(state="budget_limited", api_state="budget_limited", stop_reason="Budget global insuffisant pour une recherche d'erreurs.")
            return
        if totals["calls"] + 4 > api_limit:
            value.update(state="api_call_limit", api_state="api_call_limit", stop_reason="Appels globaux insuffisants pour soumettre et récupérer une recherche d'erreurs.")
            return
        _begin_error_query(store, value)
        return
    _begin_agency_search(store, value)


def run_hunt(store, hunt_id, *, client=None, collector=collect_page, progress=print, stop_after_steps=None,
             inventory_publisher=None):
    """Resume a hunt; one check step is one existing bounded path-check batch.

    API construction belongs to the caller. Without a client, free work still
    runs, then the same search child is kept pending under ``access_missing``.
    """
    from .anomaly_campaign import run_anomaly_campaign, anomaly_campaign_report
    if stop_after_steps is not None and (type(stop_after_steps) is not int or stop_after_steps < 1):
        raise ValueError("stop_after_steps doit être un entier positif")
    if inventory_publisher is not None and not callable(inventory_publisher):
        raise ValueError("Publication d'inventaire invalide")
    value = _load(store, hunt_id)
    if value["state"] in FINAL_STATES - {"api_unavailable", "api_call_limit", "budget_limited"}:
        return hunt_report(store, hunt_id)
    value["cached_qualification"] = prepare_cached_qualifications(store)
    if value["state"] in {"api_unavailable", "api_call_limit", "budget_limited"}:
        value["api_state"] = value["state"]
        inventory = _inventory(store)
        expansion = _path_expansion_config(value)
        expansion_available = expansion and value["path_expansion_batches_created"] < expansion["max_batches"]
        free_current = (value.get("current") or {}).get("kind") in {"check", "grow", "expand"}
        if (not inventory.get("unchecked_wordpress_site_ids")
                and not any(source["rounds_left"] > 0 for source in value["growth_sources"])
                and not expansion_available and not free_current):
            return hunt_report(store, hunt_id)
    if value.get("active_started_at") is not None:
        value["elapsed_seconds"] += max(0, time.time() - value["active_started_at"])
    started = time.monotonic()
    base_elapsed = value["elapsed_seconds"]
    value.update(state="running", active_started_at=time.time(), stop_reason=None)
    _save(store, value)
    processed = 0
    try:
        while True:
            inventory = _inventory(store)
            _cache_inventory(value, inventory, publisher=inventory_publisher, progress=progress)
            _save(store, value)
            progress(f"[{hunt_id}] WordPress avec anomalie qualifiable : {inventory['summary']['count']}/{value['config']['target']}")
            if inventory["summary"]["count"] >= value["config"]["target"]:
                value.update(state="target_reached", stop_reason="Objectif de sites WordPress distincts avec anomalie sourcée atteint.")
                break
            if base_elapsed + time.monotonic() - started >= value["config"]["max_seconds"]:
                value.update(state="duration_limited", stop_reason="Durée cumulée du plan atteinte ; aucun budget recréé.")
                break
            if value["current"] is None:
                with store.transaction():
                    _begin_next(store, value, inventory)
                    _save(store, value)
                if value["state"] in FINAL_STATES:
                    break
            current = value["current"]
            # Keep enough room for the existing child's own remaining ceiling.
            # We stop conservatively rather than silently shrinking or resetting
            # an already committed child budget during resume.
            remaining = value["config"]["max_seconds"] - (base_elapsed + time.monotonic() - started)
            if current["kind"] in {"check", "expand"}:
                step_ceiling = 600
            else:
                child = store.batch(current["id"])
                step_ceiling = max(0, child["config"]["max_seconds"] - child["elapsed_seconds"])
            if remaining < step_ceiling:
                value.update(state="duration_limited", stop_reason="Durée restante insuffisante pour le plafond du prochain sous-lot ; budget enfant conservé.")
                break
            progress(f"[{hunt_id}] {current['kind']} {current['id']}")
            finished = True
            updated = deepcopy(value)
            if current["kind"] == "check":
                run_anomaly_campaign(store, current["id"], collector=collector, progress=progress, stop_after_batches=1)
                child_report = anomaly_campaign_report(store, current["id"])
                child_state = child_report["state"]
                finished = child_state in {"complete", "limited"}
            elif current["kind"] == "expand":
                from .path_expansion import path_expansion_report, run_path_expansion
                batch = store.batch(current["id"])
                child_report = (path_expansion_report(store, current["id"])
                                if batch["state"] in {"complete", "limited"} else
                                run_path_expansion(store, current["id"], collector=collector, progress=progress))
                child_state = child_report["state"]
                finished = child_state in {"complete", "limited"}
            elif current["kind"] == "grow":
                child_report = run_growth(store, current["id"], collector=collector, progress=progress)
                child_state = child_report["batch"]["state"]
                source = next((s for s in updated["growth_sources"] if s["source_id"] == current.get("source_id")
                               or (not current.get("source_id") and s["parent_batch_id"] == current["source_parent_id"])), None)
                already_advanced = False
                if source is None:
                    # Compatibility with an older manifest saved between the
                    # parent's pointer update and completion of its action.
                    source = next((s for s in updated["growth_sources"] if s["parent_batch_id"] == current["id"]), None)
                    already_advanced = source is not None
                if source is None:
                    raise ValueError("La source de croissance du sous-lot est absente du manifeste")
                observed = child_report.get("growth", {}).get("newly_observed_client_sites", 0)
                if not already_advanced:
                    source["rounds_left"] = source["rounds_left"] - 1 if observed else 0
                    source["parent_batch_id"] = current["id"]
            elif current["kind"] == "error_search":
                from .error_search import error_search_report, run_error_search
                completed = store.batch(current["id"])["state"] in {"complete", "limited", "provider_error"}
                if client is None and not completed:
                    value.update(state="access_missing", stop_reason="Client API absent ; recherche d'erreurs conservée sans requête.")
                    break
                child_report = (error_search_report(store, current["id"]) if completed else
                                run_error_search(store, current["id"], client=client, collector=collector, progress=progress))
                child_state = child_report["state"]
                if child_state == "provider_error":
                    updated.update(api_state="api_unavailable", stop_reason="Le fournisseur a réellement refusé ou échoué ; aucun appel indéterminé n'est répété.")
            elif current["kind"] == "business_search":
                from .business import run_business
                completed = store.batch(current["id"])["state"] in {"complete", "limited"}
                if client is None and not completed:
                    value.update(state="access_missing", stop_reason="Client API absent ; cellule d'entreprises conservée sans requête.")
                    break
                child_report = (store.summary(current["id"]) if completed else
                                run_business(store, current["id"], client=client, collector=collector, progress=progress))
                child_state = child_report["batch"]["state"]
                finished = child_state in {"complete", "limited", "provider_error"}
                if child_state == "provider_error":
                    updated.update(api_state="api_unavailable", stop_reason="Le fournisseur a réellement refusé ou échoué pendant une recherche directe ; aucun appel indéterminé n'est répété.")
            else:
                adopted_finished = (current.get("adopted_existing")
                                    and store.batch(current["id"])["state"] in {"complete", "limited"})
                if client is None and not adopted_finished:
                    value.update(state="access_missing", stop_reason="Identifiants/client API absents ; sous-lot conservé sans requête.")
                    break
                child_report = (store.summary(current["id"]) if adopted_finished else
                                run_campaign(store, current["id"], client=client, collector=collector, progress=progress))
                child_state = child_report["batch"]["state"]
                if child_state == "provider_error":
                    updated.update(api_state="api_unavailable", stop_reason="Le fournisseur a réellement refusé ou échoué ; aucun appel indéterminé n'est répété.")
                if child_report.get("discoveries") or store.one("SELECT id FROM discoveries WHERE batch_id=? LIMIT 1", (current["id"],)):
                    updated["growth_sources"].append({"source_id": "search-" + current["id"], "parent_batch_id": current["id"], "rounds_left": value["config"]["growth_rounds_per_source"]})
            if finished:
                updated["actions"].append({**current, "finished_at": now(), "state": child_state})
                updated["current"] = None
            value = updated
            from .source_triage import prepare_source_analyses
            value["cached_qualification"]["source_pages"] = prepare_source_analyses(store)
            _cache_inventory(value, _inventory(store), publisher=inventory_publisher, progress=progress)
            value["elapsed_seconds"] = base_elapsed + time.monotonic() - started
            value["active_started_at"] = time.time()
            _save(store, value)
            processed += 1
            if value["state"] in FINAL_STATES:
                break
            if stop_after_steps is not None and processed >= stop_after_steps:
                value["state"] = "paused"
                break
    except ProviderError as error:
        value.update(state="api_unavailable", stop_reason=str(error))
    except BudgetExceeded as error:
        value.update(state="budget_limited", stop_reason=str(error))
    except BaseException:
        value["state"] = "interrupted"
        raise
    finally:
        value["elapsed_seconds"] = base_elapsed + time.monotonic() - started
        value["active_started_at"] = None
        _save(store, value)
    return hunt_report(store, hunt_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Plan borné et reprenable jusqu'à 50 dossiers WordPress avec anomalie")
    parser.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    parser.add_argument("--resume")
    parser.add_argument("--parents", nargs="*", default=[])
    parser.add_argument("--cities", nargs="*", default=list(DEFAULT_CITIES))
    parser.add_argument("--target", type=int, default=50)
    parser.add_argument("--pages-per-site", type=int, default=3)
    parser.add_argument("--credentials", type=Path, default=Path(".env.local"))
    parser.add_argument("--stop-after-steps", type=int)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--add-error-queries", action="store_true", help="Ajouter explicitement les trois requêtes fixes à une chasse existante")
    parser.add_argument("--add-growth-sources", nargs="+", metavar="LOT", help="Ajouter explicitement des sources gratuites à une chasse existante")
    parser.add_argument("--prioritize-error-queries", action="store_true", help="Après l'enfant actuel et les contrôles WordPress, prioriser les requêtes prévues avant entreprises et expansions ; quotas conservés")
    parser.add_argument("--prioritize-agency-sources", action="store_true", help="Après contrôles WordPress et erreurs prioritaires, passer les sources et villes d'agences prévues avant entreprises et expansions ; quotas conservés")
    parser.add_argument("--raise-api-call-limit", type=int, metavar="N", help="Amender explicitement le garde technique d'une chasse existante, sans changer son budget financier")
    parser.add_argument("--amendment-reason", help="Motif de l'augmentation explicite du garde technique")
    args = parser.parse_args(argv)
    from .cli import runner_lock
    try:
        amendment = (args.add_error_queries or args.add_growth_sources or args.prioritize_error_queries
                     or args.prioritize_agency_sources or args.raise_api_call_limit is not None)
        if amendment and (not args.resume or args.report):
            raise ValueError("Un amendement exige --resume IDENTIFIANT et ne se combine pas avec --report")
        if args.amendment_reason and args.raise_api_call_limit is None:
            raise ValueError("Le motif d'amendement exige --raise-api-call-limit")
        if args.raise_api_call_limit is not None and not args.amendment_reason:
            raise ValueError("L'augmentation du garde exige --amendment-reason")
        with (nullcontext() if args.report else runner_lock(args.db)), Store(args.db, readonly=args.report) as store:
            hunt_id = args.resume
            if args.report:
                if not hunt_id:
                    raise ValueError("--report exige --resume IDENTIFIANT")
                result = hunt_report(store, hunt_id)
            else:
                if not hunt_id:
                    hunt_id = create_hunt(store, growth_parents=args.parents, cities=args.cities,
                                          target=args.target, pages_per_site=args.pages_per_site)
                else:
                    if args.add_error_queries:
                        add_error_queries(store, hunt_id)
                    if args.add_growth_sources:
                        add_growth_sources(store, hunt_id, args.add_growth_sources)
                    if args.prioritize_error_queries:
                        prioritize_error_queries(store, hunt_id)
                    if args.prioritize_agency_sources:
                        prioritize_agency_sources(store, hunt_id)
                    if args.raise_api_call_limit is not None:
                        amend_api_call_limit(store, hunt_id, args.raise_api_call_limit, reason=args.amendment_reason)
                print("Chasse : " + hunt_id, flush=True)
                try:
                    client = DataForSEOClient(load_credentials(args.credentials))
                except (ValueError, OSError):
                    client = None
                from .target_reporting import export_anomaly_report
                result = run_hunt(store, hunt_id, client=client, stop_after_steps=args.stop_after_steps,
                                  progress=lambda message: print(message, flush=True),
                                  inventory_publisher=lambda report: export_anomaly_report(report, args.db.parent / 'exports' / 'anomalies'))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["state"] == "target_reached" or args.report else 2
    except (ValueError, OSError) as error:
        print(str(error))
        return 2
    except KeyboardInterrupt:
        print("Interruption conservée ; reprendre la même chasse avec --resume.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
