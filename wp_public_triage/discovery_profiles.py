"""Finite DataForSEO discovery scopes independent from a required city.

Profiles describe search intent, never identity, current CMS or a repair need.
Ordinary profiles use plain keywords only. The existing paid operator probe is
kept separate, fixed and explicitly priced rather than accepted as free text.
"""
from __future__ import annotations

import re
import unicodedata

from .business import business_configuration
from .campaigns import campaign_configuration
from .dataforseo import FIXED_FR_QUERY, standard_search_cost


VERSION = "serp-discovery-profile-1"
MAX_CITIES = 12
_QUALIFY_ACTIVITY = "activité à qualifier"
_PROFILES = {
    "sector": {
        "label": "Secteur d’activité",
        "description": "Sites d’entreprises d’un métier, sans ville obligatoire.",
        "requires_activity": True,
        "queries": (("official", "{activity} site officiel"), ("contact", "{activity} contact")),
    },
    "booking": {
        "label": "Réservation et rendez-vous",
        "description": "Sites proposant une réservation ou des disponibilités en ligne.",
        "requires_activity": False,
        "queries": (("booking", "réservation en ligne site officiel"),
                    ("availability", "réserver en ligne disponibilités")),
    },
    "quote": {
        "label": "Devis et prestations",
        "description": "Sites publiant un parcours de demande de devis.",
        "requires_activity": False,
        "queries": (("quote", "demande de devis en ligne entreprise"),
                    ("services", "devis prestations site officiel")),
    },
    "online_order": {
        "label": "Commande en ligne",
        "description": "Sites présentant une offre et une commande en ligne.",
        "requires_activity": False,
        "queries": (("order", "commander en ligne site officiel"),
                    ("shop", "commande en ligne boutique")),
    },
    "membership": {
        "label": "Inscription et adhésion",
        "description": "Sites d’organisations publiant une inscription ou une adhésion.",
        "requires_activity": False,
        "queries": (("registration", "inscription en ligne site officiel"),
                    ("membership", "adhésion en ligne")),
    },
    "ecommerce": {
        "label": "Boutiques WooCommerce",
        "description": "Hypothèse de recherche par technologie ; CMS à vérifier sur chaque site.",
        "requires_activity": False,
        "queries": (("official", "boutique WooCommerce site officiel"),
                    ("shop", "boutique en ligne WooCommerce")),
    },
}
_ERROR_PROFILE = "public_php_fr"
_STEP_KEYS = {"kind", "profile", "activity", "city", "query_key", "query"}


def profile_catalog():
    """Public finite catalog, without a provider call or account information."""
    ordinary = [
        {"id": key, "label": profile["label"], "description": profile["description"],
         "engine": "business", "requires_activity": profile["requires_activity"],
         "supports_activity": True,
         "supports_cities": True, "query_count": len(profile["queries"]),
         "price_class": "standard", "nominal_query_usd": str(standard_search_cost()),
         "technology_requires_evidence": True}
        for key, profile in _PROFILES.items()
    ]
    return ordinary + [{"id": _ERROR_PROFILE, "label": "Avertissements PHP publics en .fr",
        "description": "Sonde fixe majorée ; résultats à distinguer des tutoriels puis à revérifier.",
        "engine": "public_error", "requires_activity": False, "supports_activity": False, "supports_cities": False,
        "query_count": 1, "price_class": "operator_5x",
        "nominal_query_usd": str(standard_search_cost("undefined_key_fr")),
        "technology_requires_evidence": True}]


def _plain_scope(value):
    if not isinstance(value, str):
        raise ValueError("Indiquer une recherche en texte simple")
    value = unicodedata.normalize("NFKC", value)
    if ("%" in value or any(unicodedata.category(char).startswith("C") for char in value)
            or re.search(r"(?:^|\s)(?:AND|OR|NOT)(?:\s|$)", value)
            or re.search(r"(?:^|\s)-", value)):
        raise ValueError("Indiquer une recherche en texte simple, sans opérateur ni encodage")
    return value


def _activity(value, *, required=False):
    if value is None or value == "":
        if required:
            raise ValueError("Indiquer un secteur d’activité en texte simple")
        return None
    # DataForSEO decodes percent escapes in keywords. Reject encoded operators
    # as well as their compatibility-width spelling before the paid scope exists.
    return business_configuration(city="France", activity=_plain_scope(value))["activity"]


def _cities(values):
    if values is None or values == [] or values == ():
        return [None]
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_CITIES:
        raise ValueError("Indiquer au maximum douze villes, ou laisser vide pour toute la France")
    normalized = []
    for city in values:
        clean = campaign_configuration([_plain_scope(city)])["cities"][0]
        if clean.casefold() == "france":
            if len(values) != 1:
                raise ValueError("La portée France ne se combine pas avec une liste de villes")
            return [None]
        if clean.casefold() not in {value.casefold() for value in normalized}:
            normalized.append(clean)
    return sorted(normalized, key=str.casefold)


def build_profile_requests(profile, activity=None, cities=None):
    """Return exact, deterministic one-query requests, without starting work."""
    if profile == _ERROR_PROFILE:
        if (activity is not None and activity != "") or cities not in (None, [], ()):
            raise ValueError("La sonde PHP fixe n’utilise ni secteur ni ville")
        return [{"kind": "error_search", "profile": profile, "activity": None, "city": None,
                 "query_key": "undefined_key_fr", "query": FIXED_FR_QUERY}]
    if not isinstance(profile, str) or profile not in _PROFILES:
        raise ValueError("Profil de découverte non reconnu")
    definition = _PROFILES[profile]
    selected_activity = _activity(activity, required=definition["requires_activity"])
    requests = []
    for city in _cities(cities):
        for query_key, template in definition["queries"]:
            query = template.format(activity=selected_activity)
            if profile != "sector" and selected_activity:
                query = selected_activity + " " + query
            if city:
                query += " " + city
            requests.append({"kind": "discovery_profile", "profile": profile,
                             "activity": selected_activity, "city": city,
                             "query_key": query_key, "query": query})
    return requests


def _validated_request(request):
    if not isinstance(request, dict) or set(request) != _STEP_KEYS:
        raise ValueError("Requête de profil invalide")
    profile, city = request.get("profile"), request.get("city")
    requests = build_profile_requests(profile, request.get("activity"), [city] if city is not None else None)
    if request not in requests:
        raise ValueError("Le profil et sa requête exacte sont incohérents")
    return request


def discovery_profile_configuration(request, *, max_api_calls=None):
    """Prepare one existing collector configuration from a validated request."""
    request = _validated_request(request)
    if request["profile"] == _ERROR_PROFILE:
        from .error_search import error_search_configuration
        options = {} if max_api_calls is None else {"max_api_calls": max_api_calls}
        return error_search_configuration("undefined_key_fr", **options)
    selected_activity = request["activity"] or _QUALIFY_ACTIVITY
    config = business_configuration(city=request["city"] or "France", activity=selected_activity,
                                    max_api_calls=max_api_calls)
    return {**config, "queries": [request["query"]], "append_city": False, "poll_seconds": 60,
            "discovery_profile_kind": VERSION, "search_profile": request["profile"],
            "profile_activity": request["activity"], "profile_city": request["city"],
            "profile_query_key": request["query_key"], "geography_policy": "search_scope_not_observed_location"}


def validate_discovery_profile_configuration(config):
    """Check saved paid scope before dispatch; caps may be reduced by the owner."""
    if not isinstance(config, dict) or config.get("discovery_profile_kind") != VERSION:
        raise ValueError("Version de profil de découverte invalide")
    profile = config.get("search_profile")
    if not isinstance(profile, str) or profile not in _PROFILES:
        raise ValueError("Profil d’entreprise non reconnu")
    requests = build_profile_requests(profile, config.get("profile_activity"),
                                      [config["profile_city"]] if config.get("profile_city") is not None else None)
    request = next((value for value in requests if value["query_key"] == config.get("profile_query_key")), None)
    if request is None:
        raise ValueError("Requête du profil non reconnue")
    expected = discovery_profile_configuration(request)
    for key in ("queries", "append_city", "search_mode", "channel", "city", "activity", "country", "language",
                "discovery_profile_kind", "search_profile", "profile_activity", "profile_city",
                "profile_query_key", "geography_policy"):
        if config.get(key) != expected[key]:
            raise ValueError("Configuration de profil incohérente : " + key)
    if config.get("search_preset") or config.get("direct_discovery_kind") or config.get("search_city_by_query"):
        raise ValueError("Le profil ne peut pas modifier sa portée fournisseur")
    return config


def is_discovery_profile_search(config):
    try:
        validate_discovery_profile_configuration(config)
    except (ValueError, TypeError, KeyError):
        return False
    return True
