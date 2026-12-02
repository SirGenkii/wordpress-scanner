"""Campagne bornée de découverte WordPress, avec le registre financier existant."""
from .pipeline import configuration, run_batch
from .storage import DEFAULT_CAMPAIGN_API_CALLS, HARD_MAX_API_CALLS


def campaign_configuration(cities=("Grenoble", "Saint-Étienne", "Annecy"), max_cost_usd="0.10", *,
                           max_api_calls=DEFAULT_CAMPAIGN_API_CALLS):
    if type(max_api_calls) is not int or not 1 <= max_api_calls <= HARD_MAX_API_CALLS:
        raise ValueError("Limite technique API invalide")
    if not isinstance(cities, (list, tuple)) or not 1 <= len(cities) <= 3:
        raise ValueError("Une campagne accepte de une à trois villes")
    normalized = []
    for city in cities:
        if not isinstance(city, str):
            raise ValueError("Ville invalide")
        city = configuration(city=city)["city"].strip()
        if any(char in city for char in '\"*+|[]()<>\\'):
            raise ValueError("Indiquer une ville en texte simple")
        if city not in normalized:
            normalized.append(city)
    # Reordering the same scope must resume its existing campaign rather than
    # silently allocating a new batch and collection quota.
    normalized.sort(key=str.casefold)
    region = " / ".join(normalized)
    if len(region) > 100:
        raise ValueError("Libellé des villes trop long")
    return {**configuration(city=region, max_cost_usd=max_cost_usd, search_mode="standard"),
            "campaign_kind": "wp_discovery", "cities": normalized,
            "queries": ["agence WordPress " + city for city in normalized], "poll_seconds": 60,
            "search_city_by_query": {"agence WordPress " + city: city for city in normalized},
            "max_api_calls": max_api_calls, "max_agencies": 20, "max_pages_per_agency": 20,
            "max_projects_per_agency": 15, "max_clients_per_agency": 15,
            "max_depth": 3, "max_gets": 500, "max_seconds": 900, "task_seconds": 30,
            "cache_max_age_hours": 48, "geography_policy": "search_relevance"}


def run_campaign(store, batch_id, client, **kwargs):
    batch = store.batch(batch_id)
    if batch["source"] not in {"dataforseo", "firecrawl"} or batch["config"].get("campaign_kind") != "wp_discovery":
        raise ValueError("Le lot n'est pas une campagne WordPress")
    run_batch(store, batch_id, client=client, **kwargs)
    from .qualification import qualify_batch
    from .front import analyze_front_batch
    qualification_run = qualify_batch(store, batch_id)
    front_run = analyze_front_batch(store, batch_id)
    result = store.summary(batch_id)
    result["qualification_run"] = qualification_run
    result["front_run"] = front_run
    return result
