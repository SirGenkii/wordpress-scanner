"""Bounded provider-database discovery with the corpus' persistent ledger.

A provider listing or technology classification is a discovery source, never a
local CMS, address or business-identity observation. One finite Live request is
made per batch; an uncertain paid request is not repeated automatically.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json

from .business import business_configuration
from .dataforseo import DataForSEOClient, ProviderError, database_search_cost
from .pipeline import (_account_call, _api_operation, _partial_standard_batches,
                       _remaining, _standard_read_liability)
from .provider_settings import OperatorLimitDeferred, limit_status
from .storage import BudgetExceeded, dumps, microusd


VERSION = "database-discovery-2"
LEGACY_VERSION = "database-discovery-1"
DEFAULT_LIMIT = 50
MAX_RESULTS = 100
_QUALIFY_ACTIVITY = "activité à qualifier"
_SOURCES = {
    "business_listings": {
        "label": "Fiches d’entreprises par secteur",
        "description": "Entreprises d’une catégorie en France ; leur site et leur identité restent à vérifier.",
        "provenance": "dataforseo_business_listings",
    },
    "technology": {
        "label": "Domaines par technologie",
        "description": "Domaines classés WordPress ou WooCommerce par DataForSEO ; détection actuelle à confirmer.",
        "provenance": "dataforseo_domains_by_technology",
    },
}
_CATEGORIES = {
    "catering_service": ("Traiteurs", "traiteur"),
    "campground": ("Campings", "camping"),
    "training_center": ("Organismes de formation", "organisme de formation"),
    "florist": ("Fleuristes", "fleuriste"),
    "event_planner": ("Organisation d’événements", "organisation d’événements"),
    "hotel": ("Hôtels", "hôtel"),
    "restaurant": ("Restaurants", "restaurant"),
    "beauty_salon": ("Instituts de beauté", "institut de beauté"),
    "plumber": ("Plombiers", "plombier"),
    "roofing_contractor": ("Couvreurs", "couvreur"),
    "photographer": ("Photographes", "photographe"),
}
_TECHNOLOGIES = {"wordpress": "WordPress", "woocommerce": "WooCommerce"}


def _request(source, category, technology, limit):
    if not isinstance(source, str) or source not in _SOURCES:
        raise ValueError("Source de base DataForSEO non reconnue")
    if source == "business_listings":
        if technology is not None and technology != "":
            raise ValueError("Une recherche de fiches n’utilise pas de technologie")
        selector = category
    else:
        if category is not None and category != "":
            raise ValueError("Une recherche par technologie n’utilise pas de catégorie métier")
        selector = technology
    try:
        payload = DataForSEOClient._database_payload(source, selector, limit=limit, country="FR")
    except ProviderError as error:
        raise ValueError(str(error)) from None
    return payload


def database_discovery_configuration(source, *, category=None, technology=None,
                                     limit=DEFAULT_LIMIT, max_api_calls=None):
    """Prepare a national business batch without issuing a provider request."""
    _request(source, category, technology, limit)
    category = category if source == "business_listings" else None
    technology = technology if source == "technology" else None
    activity = _CATEGORIES.get(category, (None, category))[1] if category else _QUALIFY_ACTIVITY
    config = business_configuration(city="France", activity=activity, max_api_calls=max_api_calls)
    return {**config, "queries": [], "append_city": False,
            "max_businesses": limit, "max_gets": 300,
            "database_discovery_kind": VERSION, "database_source": source,
            "database_category": category, "database_technology": technology,
            "database_limit": limit,
            "geography_policy": "provider_scope_not_observed_location"}


def validate_database_discovery_configuration(config):
    """Revalidate the complete paid scope before account access or reservation."""
    if not isinstance(config, dict) or config.get("database_discovery_kind") not in (VERSION, LEGACY_VERSION):
        raise ValueError("Version de découverte par base invalide")
    expected = database_discovery_configuration(
        config.get("database_source"), category=config.get("database_category"),
        technology=config.get("database_technology"), limit=config.get("database_limit"))
    # Existing rows keep their original request identity and paid result. The
    # corrected canonical-name request is a new contract, never a hidden repost.
    expected["database_discovery_kind"] = config["database_discovery_kind"]
    for key in ("database_discovery_kind", "database_source", "database_category",
                "database_technology", "database_limit", "queries", "append_city",
                "max_businesses", "search_mode", "channel", "city", "activity",
                "country", "language", "geography_policy"):
        if config.get(key) != expected[key]:
            raise ValueError("Configuration de base incohérente : " + key)
    if any(config.get(key) for key in ("search_preset", "direct_discovery_kind",
            "search_city_by_query", "discovery_profile_kind", "search_profile",
            "business_query_policy")):
        raise ValueError("La découverte par base ne peut pas modifier sa portée fournisseur")
    return config


def database_query_key(config):
    """Canonical finite request identity, shared by paid reservation and replay."""
    validate_database_discovery_configuration(config)
    request = {"source": config["database_source"], "country": "FR",
               "category": config["database_category"],
               "technology": config["database_technology"],
               "limit": config["database_limit"]}
    if config["database_discovery_kind"] == VERSION:
        request["contract"] = VERSION
    return dumps(request)


def database_discovery_catalog(source=None, category=None, technology=None, limit=DEFAULT_LIMIT):
    """Free catalogue and exact request/cost preview; no DB or account access."""
    result = {"sources": [{"id": key, "label": value["label"], "description": value["description"]}
                          for key, value in _SOURCES.items()],
              "technologies": [{"id": key, "label": value} for key, value in _TECHNOLOGIES.items()],
              "categories": [{"id": key, "label": value[0]} for key, value in _CATEGORIES.items()],
              "country": "FR", "country_label": "France",
              "default_limit": DEFAULT_LIMIT, "max_results": MAX_RESULTS}
    if source is not None:
        request = _request(source, category, technology, limit)
        label = (_CATEGORIES.get(category, (category, None))[0] if source == "business_listings"
                 else _TECHNOLOGIES[technology])
        result["preview"] = {
            "source": source, "scope_label": "France", "query_count": 1,
            "result_limit": limit, "request": request,
            "description": f"{_SOURCES[source]['label']} · {label} · {limit} résultats au maximum",
            "nominal_cost_usd": format(database_search_cost(source, limit), "f"),
            "cost_notice": "Estimation maximale d’une requête Live et des résultats demandés ; les fiches sans site et les doublons restent facturables. Aucune pagination automatique. Les plafonds communs et le coût retourné par le fournisseur restent appliqués.",
        }
    return result


def _previous_result(call):
    if call["state"] != "done":
        raise ProviderError("Appel de base précédent non abouti ; aucun nouvel appel automatique.",
                            indeterminate=call["state"] in {"running", "indeterminate"})
    try:
        result = json.loads(call["result_json"])
    except (ValueError, TypeError):
        raise ProviderError("Résultat de base conservé illisible ; aucun nouvel appel automatique.") from None
    if not isinstance(result, dict) or result.get("state") != "done" or not isinstance(result.get("items"), list):
        raise ProviderError("Résultat de base conservé invalide ; aucun nouvel appel automatique.")
    return result


def _store_items(store, batch_id, config, query, call, result):
    with store.transaction():
        for item in result["items"]:
            store.add_discovery(batch_id, _SOURCES[config["database_source"]]["provenance"],
                                query, item, call["id"], observed_at=call["created_at"])


def _guard_new_request(store, batch, estimate):
    # Already-paid Standard searches must retain enough call slots to read
    # their results. Do not spend a new Live request while a partially-paid
    # Standard group still needs its remaining submissions.
    if _partial_standard_batches(store):
        raise BudgetExceeded("Reprendre les lots Standard partiellement engagés avant une nouvelle recherche de base")
    pending = _standard_read_liability(store)
    pending_batches = {parent for parent, _ in pending}
    _, account = _account_call(store, batch["id"])
    required = 1 + (account is None) + len(pending) + len(pending_batches)
    if store.api_totals()["calls"] + required > store.api_call_limit(batch["id"]):
        raise BudgetExceeded("Appels API restants insuffisants pour le compte et la recherche de base")
    store.check_api_cost(batch["id"], microusd(estimate))
    limits = limit_status(store)
    if (limits["daily_api_calls"] is not None
            and limits["daily_usage"]["calls"] + required > limits["daily_api_calls"]):
        raise OperatorLimitDeferred("Nombre quotidien local d’appels API insuffisant ; reprise différée (UTC)")


def _validated_result(result, limit, estimate):
    if not isinstance(result, dict):
        raise ProviderError("Résultat de base invalide.", indeterminate=True)
    reported = None
    try:
        value = result.get("cost_usd")
        if isinstance(value, bool) or value is None:
            raise ValueError
        cost = Decimal(str(value))
        if not cost.is_finite() or cost < 0:
            raise ValueError
        reported = str(cost)
    except (ValueError, InvalidOperation):
        raise ProviderError("Coût de base absent ou invalide.", indeterminate=True) from None
    if cost > estimate:
        raise ProviderError("Coût de base supérieur au montant réservé ; arrêter le lot.", reported_cost=reported)
    if (result.get("state") != "done" or not isinstance(result.get("items"), list)
            or len(result["items"]) > limit
            or any(not isinstance(item, dict) or not isinstance(item.get("url"), str)
                   for item in result["items"])):
        raise ProviderError("Résultat de base invalide.", reported_cost=reported)
    return result


def discover_database(store, batch_id, client, deadline, progress=print):
    """One reserved Live request, or a replay with the original dated evidence."""
    batch = store.batch(batch_id)
    if batch["source"] != "business":
        raise ValueError("La découverte par base exige un lot d’entreprises")
    config = validate_database_discovery_configuration(batch["config"])
    query = database_query_key(config)
    operation = config["database_source"]
    estimate = database_search_cost(operation, config["database_limit"])
    _remaining(deadline)
    existing = store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=? AND query=?",
                         (batch_id, operation, query))
    if existing is not None:
        result = _previous_result(existing)
        _validated_result(result, config["database_limit"], estimate)
        _store_items(store, batch_id, config, query, existing, result)
        return result
    if config["database_discovery_kind"] == LEGACY_VERSION and operation == "technology":
        raise ProviderError("Ancien filtre de technologie non soumis ; créer une campagne avec les noms canoniques, sans répéter cet ancien lot.")
    if client is None:
        raise ProviderError("Identifiants API requis pour cette recherche de base")
    _guard_new_request(store, batch, estimate)
    _, account = _api_operation(store, batch_id, client, "account", "account", deadline)
    if Decimal(account["balance_usd"]) < estimate:
        raise ProviderError("Crédit API disponible insuffisant pour la recherche de base.")
    client.timeout = min(30, _remaining(deadline))
    with store.transaction():
        call, fresh = store.reserve_api(batch_id, operation, query, estimate)
    if not fresh:
        result = _previous_result(call)
        _validated_result(result, config["database_limit"], estimate)
    else:
        try:
            if operation == "business_listings":
                result = client.business_listings(config["database_category"],
                                                  limit=config["database_limit"], country="FR")
            else:
                result = client.domains_by_technology(config["database_technology"],
                                                      limit=config["database_limit"], country="FR")
            _validated_result(result, config["database_limit"], estimate)
        except ProviderError as error:
            store.finish_api(call["id"], error=str(error), indeterminate=error.indeterminate,
                             reported_cost=error.reported_cost)
            raise
        store.finish_api(call["id"], result=result)
    _store_items(store, batch_id, config, query, call, result)
    progress("Source de base DataForSEO : résultats conservés ; qualification publique à poursuivre.")
    return result
