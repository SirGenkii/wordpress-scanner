"""Découverte directe d'entreprises ; observations et budget communs au corpus.

Le nom historique ``tasks.agency_id`` désigne ici l'organisation candidate qui
porte le site. Cela ne crée aucune relation d'agence ni référence de portfolio.
"""
from __future__ import annotations

from collections import Counter
import json
import re
import time
from urllib.parse import unquote, urlsplit

from .business_identity import IDENTITY_VERSION, extract_business
from .collection import collect_page, host_key, normalize_url
from .dataforseo import ProviderError
from .discovery import discovery_selection
from .pipeline import AccountRateDeferred, RequestReservation, _cached_page, configuration, discover_agencies, record_page
from .qualification import _page_for_analysis, qualify_batch
from .storage import BudgetExceeded, HARD_MAX_API_CALLS, dumps, now, site_key


BUSINESS_LIMITS = {"max_businesses": 10, "max_business_pages": 3, "max_gets": 100,
                   "max_seconds": 600, "task_seconds": 30}
SELECTOR_VERSION = "business-selection-7"
_DIRECTORIES = {"pagesjaunes.fr", "yelp.fr", "yelp.com", "tripadvisor.fr", "tripadvisor.com",
                "starofservice.com", "travaux.com", "trustup.fr", "hoodspot.fr", "118000.fr",
                "118712.fr", "societe.com", "pappers.fr", "malt.fr", "habitatpresto.com",
                "allovoisins.com", "travauxapart.fr", "prontopro.fr", "nosavis.com", "mairie.com", "telephone.city", "bilik.fr",
                "mappy.com", "petitfute.com", "petitfute.es", "assoce.fr", "cerfapp.fr",
                "annuaire-entreprises.data.gouv.fr", "net1901.org", "justacote.com",
                "menuisier.info", "houzz.com", "vidasso.fr"}
_JOB_BOARDS = {"indeed.com", "indeed.fr"}
_SOCIAL = {"facebook.com", "instagram.com", "linkedin.com", "youtube.com", "tiktok.com",
           "x.com", "twitter.com", "pinterest.com", "google.com", "google.fr", "reddit.com", "redd.it", "helloasso.com"}
# Publisher roles observed in the direct-business searches, not inferred from
# the listed organisation's name, CMS or location. Mixed portals stay scoped to
# their observed directory routes; their other pages remain candidates.
_DIRECTORY_ROUTES = {"annecy-ville.fr": "/pro/", "acteurs-du-nord-isere.fr": "/services/",
                     "campingfrance.com": "/recherchez-votre-camping/",
                     "quimper-tourisme.bzh": ("/camping/", "/en/camping/")}
# These two observed language editions publish third-party tourism profiles.
# Keep the rule on their exact hosts and /fiche/ namespace: a profile's camping
# title/address and the publisher's CMS do not identify the camping's own site.
_TOURISM_PROFILE_HOSTS = {"golfedumorbihan.es", "golfedumorbihan.nl"}
_PLATFORM_ROUTES = {"animaute.fr": "/gardiens-animaux-", "mykookie.pet": "/hotel-pension/",
                    "cozycozy.com": "/fr/camping-"}
# Additional intermediary namespaces observed in the paid H search results.
# These rules require the exact publisher host (after removing www), unlike
# the older domain-wide policies above. Other routes, language editions and
# subdomains remain unclassified; neither a client's name nor its CMS is used.
_OBSERVED_PLATFORM_ROUTES = {"airbnb.fr": "/rooms/"}
_OBSERVED_DIRECTORY_ROUTES = {
    "mapquest.com": ("/fr/hauts-de-france/", "/fr/nord/", "/fr/pays-de-la-loire/"),
    "annuaire.lavoixdunord.fr": "/annuaire/",
    "lesentreprisesdupaysage.fr": "/localiser-un-paysagiste/",
    "ille-et-vilaine-tourisme.bzh": "/sejourner/hebergements/campings-saint-malo/",
    "tourismebretagne.com": "/preparer-mon-sejour/ou-dormir/tous-les-hebergements/",
}
_OBSERVED_DIRECTORY_PATTERNS = {
    "toocamp.com": re.compile(r"^/france/camping-[^/]+-v[0-9]+\.html$"),
}
_EDITORIAL_PUBLISHERS = {"wikipedia.org", "ledauphine.com", "fest.fr", "leticketlyonnais.fr", "jds.fr"}
_SUPPORT_PATH = re.compile(r"(?:^|/)(?:knowledgebase|knowledge-base|kb|wordpress-kennisbank|stati-wordpress)(?:/|$)|(?:^|/)(?:fix-error-|kak-ispravit-|het-oplossen-van-|how-to-(?:fix|resolve|repair|solve)-)", re.I)
_SUPPORT_TITLE = re.compile(r"^\s*(?:حل\s+مشکل|как\s+исправить|het\s+oplossen\s+van)\b|\bhow\s+to\s+(?:fix|resolve|repair|solve)\b", re.I)


def business_configuration(city="Lyon", activity="plombier", max_cost_usd="0.10", *, max_api_calls=None):
    if not isinstance(activity, str) or not 1 <= len(activity.strip()) <= 100 or any(ord(char) < 32 for char in activity):
        raise ValueError("Activité de recherche invalide")
    activity = activity.strip()
    if any(char in activity for char in ':"*+|[]()<>\\'):
        raise ValueError("Indiquer un métier en texte simple, sans opérateur de recherche")
    config = configuration(city=city, max_cost_usd=max_cost_usd, search_mode="standard")
    if max_api_calls is not None:
        if type(max_api_calls) is not int or not 1 <= max_api_calls <= HARD_MAX_API_CALLS:
            raise ValueError(f"Limite technique API entre 1 et {HARD_MAX_API_CALLS} appels requise")
        config["max_api_calls"] = max_api_calls
    return {**config, **BUSINESS_LIMITS, "channel": "business", "activity": activity,
            "queries": [f"{activity} {city}"], "poll_seconds": 120,
            "identity_version": IDENTITY_VERSION, "geography_policy": "observed_address",
            "cache_max_age_hours": 24}


def is_standard_business_search(config):
    """Recognize the two existing paid business scopes without changing either."""
    if (not isinstance(config, dict) or config.get("channel") != "business"
            or config.get("search_mode") != "standard" or config.get("direct_discovery_kind")
            or config.get("search_provider") == "firecrawl"
            or config.get("search_preset") or config.get("append_city", True) is not True):
        return False
    city, activity = config.get("city"), config.get("activity")
    if not all(isinstance(value, str) and value.strip() for value in (city, activity)):
        return False
    policy = config.get("business_query_policy")
    if policy not in {None, "own-site-suffix-1"}:
        return False
    query = activity + " " + city + (" site officiel" if policy == "own-site-suffix-1" else "")
    return config.get("queries") == [query]


def _publisher_route(host, path, routes):
    return any((host == domain or host.endswith("." + domain))
               and (path == route.rstrip("/") or path.startswith(route))
               for domain, values in routes.items()
               for route in ((values,) if isinstance(values, str) else values))


def business_selection(item):
    """Conserver les exclusions comme découvertes, sans les traiter en entreprises."""
    selected = discovery_selection(item)
    if selected in {"invalid_url", "unresolved_redirect"}:
        return selected
    parsed = urlsplit(item["url"])
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if any(host == domain or host.endswith("." + domain) for domain in _SOCIAL):
        return "platform_candidate"
    if host in _OBSERVED_PLATFORM_ROUTES and _publisher_route(host, parsed.path, _OBSERVED_PLATFORM_ROUTES):
        return "platform_candidate"
    if _publisher_route(host, parsed.path, _PLATFORM_ROUTES):
        return "platform_candidate"
    if any(host == domain or host.endswith("." + domain) for domain in _DIRECTORIES):
        return "directory_candidate"
    if _publisher_route(host, parsed.path, _DIRECTORY_ROUTES):
        return "directory_candidate"
    if host in _OBSERVED_DIRECTORY_ROUTES and _publisher_route(host, parsed.path, _OBSERVED_DIRECTORY_ROUTES):
        return "directory_candidate"
    if host in _OBSERVED_DIRECTORY_PATTERNS and _OBSERVED_DIRECTORY_PATTERNS[host].fullmatch(parsed.path):
        return "directory_candidate"
    if host in _TOURISM_PROFILE_HOSTS and (parsed.path == "/fiche" or parsed.path.startswith("/fiche/")):
        return "directory_candidate"
    if any(host == domain or host.endswith("." + domain) for domain in _JOB_BOARDS):
        return "job_candidate"
    if any(host == domain or host.endswith("." + domain) for domain in _EDITORIAL_PUBLISHERS):
        return "editorial_candidate"
    title = str(item.get("title") or "")
    if selected == "directory_candidate" or re.search(r"annuaire|comparatif|classement|top\s+\d+|(?:les\s+)?meilleur(?:e)?s\s+(?:\d+\s+)?(?:plombiers|entreprises|artisans|professionnels)", title, re.I):
        return "directory_candidate"
    if re.search(r"offres? d.emploi|recrutement|\bjobs?\b|^emplois?\s*:", title + " " + parsed.path, re.I):
        return "job_candidate"
    if (re.search(r"(?:^|/)(?:blog|actualites|articles?|guides?)(?:/|$)", parsed.path, re.I)
            or _SUPPORT_PATH.search(unquote(parsed.path)) or _SUPPORT_TITLE.search(title)):
        return "editorial_candidate"
    return "business_candidate"


def _selection_reason(item, selection):
    if selection == "job_candidate":
        host = (urlsplit(item["url"]).hostname or "").lower().removeprefix("www.")
        board = any(host == domain or host.endswith("." + domain) for domain in _JOB_BOARDS)
        return "excluded_job_board" if board else "excluded_job_listing"
    return {"directory_candidate": "excluded_directory", "platform_candidate": "excluded_platform",
            "editorial_candidate": "excluded_editorial", "business_candidate": "candidate_requires_identity_activity_address"}.get(selection, selection)


def _business_batch(store, batch_id):
    batch = store.batch(batch_id)
    config = batch["config"]
    if batch["source"] != "business" or config.get("channel") != "business" or config.get("search_mode") != "standard":
        raise ValueError("Le lot n'est pas une recherche directe d'entreprises Standard")
    imported = config.get("direct_discovery_kind") == "public-business-links-1"
    database = bool(config.get("database_discovery_kind") or config.get("database_source"))
    if database:
        from .database_discovery import validate_database_discovery_configuration
        validate_database_discovery_configuration(config)
    if config.get("discovery_profile_kind") or config.get("search_profile"):
        from .discovery_profiles import validate_discovery_profile_configuration
        validate_discovery_profile_configuration(config)
    if imported:
        from .public_business_links import validate_child_structure
        validate_child_structure(config)
    if not isinstance(config.get("queries"), list) or len(config["queries"]) != (0 if imported or database else 1):
        raise ValueError("Une seule requête est autorisée par lot d'entreprises")
    for key, maximum in BUSINESS_LIMITS.items():
        if database:
            maximum = {"max_businesses": 100, "max_gets": 300}.get(key, maximum)
        elif config.get("search_provider") == "firecrawl" and key == "max_businesses":
            maximum = 50
        value = config.get(key)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Limite d'entreprises invalide : " + key)
    return batch


def _seed_businesses(store, batch_id):
    config = _business_batch(store, batch_id)["config"]
    with store.transaction():
        for discovery in store.rows("SELECT * FROM discoveries WHERE batch_id=? ORDER BY id", (batch_id,)):
            item = json.loads(discovery["data_json"])
            if business_selection(item) != "business_candidate":
                continue
            try:
                url = normalize_url(item.get("import_fetch_url", item["url"]) if config.get("direct_discovery_kind") == "public-business-links-1" else item["url"])
                identity = site_key(url)
            except (ValueError, UnicodeError):
                continue
            if config.get("direct_discovery_kind") == "public-business-links-1":
                from .public_business_links import latest_context_review, destination_sources_allowed
                review = latest_context_review(store, item["url"], config)
                if (review and review["decision"] == "rejected") or not destination_sources_allowed(store, batch_id, item):
                    continue
            existing = store.one("SELECT id,identity_key FROM sites WHERE identity_key=?", (identity,))
            target = store.one("SELECT * FROM business_targets WHERE batch_id=? AND site_id=?", (batch_id, existing["id"])) if existing else None
            count = store.one("SELECT COUNT(*) AS n FROM business_targets WHERE batch_id=?", (batch_id,))["n"]
            if target is None and count >= config["max_businesses"]:
                continue
            if target is None:
                site_id = store.site(url)
                organization = store.one("SELECT * FROM organizations WHERE site_id=?", (site_id,))
                if organization is None:
                    cursor = store.db.execute("INSERT INTO organizations(site_id,name,role) VALUES (?,?,?)",
                                              (site_id, str(item.get("title") or parsed_host(url))[:300], "business"))
                    organization = store.one("SELECT * FROM organizations WHERE id=?", (cursor.lastrowid,))
                store.db.execute("INSERT OR IGNORE INTO organization_roles(organization_id,role) VALUES (?,?)", (organization["id"], organization["role"]))
                store.db.execute("INSERT OR IGNORE INTO organization_roles(organization_id,role) VALUES (?,'business')", (organization["id"],))
                cursor = store.db.execute("INSERT INTO business_targets(batch_id,site_id,organization_id) VALUES (?,?,?)", (batch_id, site_id, organization["id"]))
                target = store.one("SELECT * FROM business_targets WHERE id=?", (cursor.lastrowid,))
            entry = store.one("SELECT url FROM tasks WHERE batch_id=? AND agency_id=? AND kind='client' ORDER BY id LIMIT 1", (batch_id, target["organization_id"]))
            store.enqueue(batch_id, target["organization_id"], entry["url"] if entry else url, "client", priority=1,
                          discovery_id=discovery["id"], evidence={"kind": "direct_business_discovery", "target_id": target["id"],
                          "url_exact": discovery["url"], "query": discovery["query"], "source": discovery["source"]})


def parsed_host(url):
    return urlsplit(url).hostname or url


def _empty_identity(page, reason):
    return {"identity_version": IDENTITY_VERSION, "name": None, "identity_state": "candidate", "identity_evidence": [],
            "activity_state": "unknown", "activity_evidence": [], "location_state": "unknown", "address_evidence": [],
            "other_address_evidence": [], "service_area_evidence": [], "qualification_links": [], "limitations": [reason],
            "coverage": {"limits_reached": [], "rendered": False}}


def _record_business_page(store, task, page):
    batch = _business_batch(store, task["batch_id"])
    config = batch["config"]
    with store.transaction():
        # Le transport/persistage est partagé, mais jamais la branche références
        # d'agence de record_page. La tâche SQL garde son rôle business_identity.
        observation_id = record_page(store, {**task, "kind": "client"}, page)
        target = store.one("SELECT * FROM business_targets WHERE batch_id=? AND organization_id=?", (task["batch_id"], task["agency_id"]))
        if store.one("SELECT id FROM business_assessments WHERE target_id=? AND observation_id=? AND analyzer_version=?", (target["id"], observation_id, IDENTITY_VERSION)):
            return
        content_type = str(page.get("content_type") or "").lower().split(";", 1)[0].strip()
        usable = (page.get("status") == 200 and not page.get("error") and not page.get("external_redirect")
                  and not page.get("compressed") and not page.get("raw_expired")
                  and isinstance(page.get("text"), str) and content_type in {"", "text/html", "application/xhtml+xml"})
        result = extract_business(page["final_url"], page["text"], city=batch["city"], activity=config["activity"]) if usable else _empty_identity(page, "Contenu d'identification non observé ou inexploitable")
        if ((config.get("discovery_profile_kind") and config.get("profile_city") is None)
                or config.get("database_discovery_kind")):
            # A France search scope is not a city of establishment. Keep any
            # observed addresses as evidence, without asserting a local match.
            result = {**result, "location_state": "ambiguous" if result.get("location_state") == "ambiguous" else "unknown", "qualified": False,
                      "other_address_evidence": [*result.get("other_address_evidence", []),
                                                 *result.get("address_evidence", [])],
                      "address_evidence": [], "limitations": [*result.get("limitations", []),
                          "Portée de recherche France : aucune ville d’implantation sélectionnée"]}
        partial = bool(page.get("truncated") or result.get("coverage", {}).get("limits_reached") or result.get("coverage", {}).get("challenge"))
        if partial:
            result = {**result, "identity_state": "candidate", "activity_state": "unknown", "location_state": "unknown",
                      "limitations": [*result.get("limitations", []), "Document partiel ou non exploitable : conclusions d'identité non retenues"]}
        result = {**result, "source_url": page.get("final_url"), "source_observed_at": page.get("fetched_at"),
                  "partial_source": partial, "identity_version": IDENTITY_VERSION}
        store.db.execute("INSERT INTO business_assessments(target_id,observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?,?)",
                         (target["id"], observation_id, IDENTITY_VERSION, now(), dumps(result)))
        # Les noms observés sont des preuves datées, pas une mise à jour de
        # l'identité partagée : un ancien nom ou rôle n'est jamais écrasé ici.
        if not usable or partial:
            return
        for link in result.get("qualification_links", []):
            try:
                url = normalize_url(link.get("fetch_url") or link["url"]) if isinstance(link, dict) else normalize_url(link)
            except (ValueError, UnicodeError, KeyError, TypeError):
                continue
            if config.get("direct_discovery_kind") == "public-business-links-1":
                from .public_business_links import qualification_link_allowed
                if task["depth"] >= 1 or not qualification_link_allowed(page, url):
                    continue
            if host_key(url) != host_key(task["url"]) or site_key(url) != site_key(page.get("final_url") or task["url"]) or url == task["url"]:
                continue
            count = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND agency_id=?", (task["batch_id"], target["organization_id"]))["n"]
            existing = store.one("SELECT id FROM tasks WHERE batch_id=? AND agency_id=? AND url=?", (task["batch_id"], target["organization_id"], url))
            if existing or count >= config["max_business_pages"]:
                continue
            store.enqueue(task["batch_id"], target["organization_id"], url, "business_identity", depth=task["depth"] + 1, priority=2,
                          parent_task_id=task["id"], evidence={"kind": "business_qualification_link", "target_id": target["id"],
                          "observation_id": observation_id, **(link if isinstance(link, dict) else {"url": link})})


def _aggregate(target, assessments):
    results = [row["result"] for row in assessments if row["analyzer_version"] == IDENTITY_VERSION]
    good = [result for result in results if not result.get("partial_source")]
    names = {result["name"] for result in good if result.get("identity_state") == "observed" and result.get("name")}
    identity = "ambiguous" if len(names) > 1 or any(result.get("identity_state") == "ambiguous" for result in good) else "observed" if names else "candidate"
    activity = "ambiguous" if any(result.get("activity_state") == "ambiguous" for result in good) else "observed" if any(result.get("activity_state") == "observed" for result in good) else "unknown"
    location = "ambiguous" if any(result.get("location_state") == "ambiguous" for result in good) else "address_observed" if any(result.get("location_state") == "address_observed" for result in good) else "service_area_only" if any(result.get("location_state") == "service_area_only" for result in good) else "unknown"
    evidence_keys = ("identity_evidence", "activity_evidence", "address_evidence", "other_address_evidence", "service_area_evidence")
    return {"name_observed": next(iter(names)) if len(names) == 1 else None, "identity_state": identity,
            "activity_state": activity, "location_state": location,
            "qualified": identity == "observed" and activity == "observed" and location == "address_observed",
            "limitations": list(dict.fromkeys(str(value) for result in results for value in result.get("limitations", []))),
            **{key: [dict(item, observation_id=row["observation_id"], observed_at=row["observed_at"], partial_source=bool(row["result"].get("partial_source")))
                      for row in assessments if row["analyzer_version"] == IDENTITY_VERSION for item in row["result"].get(key, [])] for key in evidence_keys}}


def business_report(store, batch_id):
    from .business_review import business_review_history
    batch = _business_batch(store, batch_id)
    targets, excluded_targets = [], []
    for target in store.rows("""SELECT b.id AS target_id,b.site_id,b.organization_id,o.name,s.identity_key AS site
                              FROM business_targets b JOIN organizations o ON o.id=b.organization_id JOIN sites s ON s.id=b.site_id
                              WHERE b.batch_id=? ORDER BY b.id""", (batch_id,)):
        discoveries = store.rows("""SELECT DISTINCT d.* FROM discoveries d JOIN task_edges e ON e.discovery_id=d.id
                                    JOIN tasks t ON t.id=e.task_id WHERE t.batch_id=? AND t.agency_id=? ORDER BY d.id""", (batch_id, target["organization_id"]))
        for row in discoveries:
            row["data"] = json.loads(row.pop("data_json"))
            row["automatic_selector_version"] = SELECTOR_VERSION
            row["automatic_selection"] = business_selection(row["data"])
            row["automatic_selection_reason"] = _selection_reason(row["data"], row["automatic_selection"])
        assessments = store.rows("""SELECT a.*,o.observed_at,t.url AS requested_url FROM business_assessments a
                                    JOIN observations o ON o.id=a.observation_id JOIN tasks t ON t.id=o.task_id
                                    WHERE a.target_id=? ORDER BY a.id""", (target["target_id"],))
        for row in assessments:
            row["result"] = json.loads(row.pop("result_json"))
        aggregate = _aggregate(target, assessments)
        automatic_eligible = any(row["automatic_selection"] == "business_candidate" for row in discoveries)
        history = business_review_history(store, target["target_id"])
        review = history[-1] if history else None
        human_override = not automatic_eligible and bool(review and review["decision"] == "accepted")
        eligible = automatic_eligible or human_override
        data = {**target, "discoveries": discoveries, "assessments": assessments, **aggregate,
                "qualification": {**aggregate, "name": aggregate["name_observed"]},
                "selector_version": SELECTOR_VERSION,
                "automatic_eligible": automatic_eligible, "human_selection_override": human_override,
                "selection_basis": "human_accepted" if human_override else "automatic" if automatic_eligible else "excluded",
                "selection_state": "human_accepted" if human_override else "active" if eligible else "excluded",
                "eligible": eligible, "review": review, "reviews": history}
        if not automatic_eligible:
            reasons = sorted({row["automatic_selection"] for row in discoveries}) or ["missing_business_discovery"]
            data["automatic_exclusion_reason"] = "Résultats sources exclus par la sélection automatique : " + ", ".join(reasons)
            data["automatic_exclusion_codes"] = sorted({row["automatic_selection_reason"] for row in discoveries})
            # A human's accepted context remains visible. Its publisher verdict
            # and dated identity/CMS evidence stay independent of that decision.
            data["qualified"] = False
            data["qualification"] = {**data["qualification"], "qualified": False}
        if eligible:
            targets.append(data)
        else:
            data["exclusion_reason"] = data["automatic_exclusion_reason"]
            data["exclusion_codes"] = data["automatic_exclusion_codes"]
            excluded_targets.append(data)
    selection = Counter(business_selection(json.loads(row["data_json"])) for row in store.rows("SELECT data_json FROM discoveries WHERE batch_id=?", (batch_id,)))
    import_status = {}
    if batch["config"].get("direct_discovery_kind") == "public-business-links-1":
        from .public_business_links import child_read_state
        import_status["public_business_links"] = child_read_state(store, batch_id)
    return {"batch_id": batch_id, "activity": batch["config"]["activity"], "city": batch["city"],
            **import_status,
            "selector_version": SELECTOR_VERSION, "targets": targets, "excluded_targets": excluded_targets,
            "summary": {"candidate_business_sites": len(targets), "qualified_business_sites": sum(target["qualified"] for target in targets),
                        "automatic_business_sites": sum(target["automatic_eligible"] for target in targets),
                        "human_retained_business_sites": sum(target["human_selection_override"] for target in targets),
                        "qualified_targets": sum(target["qualified"] for target in targets),
                        "excluded_business_sites": len(excluded_targets), "historical_business_sites": len(targets) + len(excluded_targets),
                        "identity_states": dict(Counter(target["identity_state"] for target in targets)),
                        "activity_states": dict(Counter(target["activity_state"] for target in targets)),
                        "location_states": dict(Counter(target["location_state"] for target in targets)),
                        "discovery_selection": dict(selection)}}


def _cancel_excluded_pending(store, batch_id, excluded_targets):
    """Écarter les seules visites non commencées, sans supprimer leurs sources."""
    skipped = 0
    with store.transaction():
        for target in excluded_targets:
            result = store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE batch_id=? AND agency_id=? AND state='pending'",
                                      (target["exclusion_reason"], now(), batch_id, target["organization_id"]))
            skipped += result.rowcount
    return skipped


def reextract_business(store, batch_id):
    """Réévaluer les observations d'identité sans appliquer les règles d'agence.

    Les versions précédentes restent en base. Le brut expiré ne donne pas une
    autorisation de collecte et produit seulement un état inconnu pour la nouvelle
    version ; une éventuelle nouvelle URL liée reste une tâche locale en attente.
    """
    _business_batch(store, batch_id)
    selection = business_report(store, batch_id)
    _cancel_excluded_pending(store, batch_id, selection["excluded_targets"])
    active_ids = {target["target_id"] for target in selection["targets"]}
    updated = 0
    for observation in store.rows("""SELECT t.*,o.id AS observation_id,o.observed_at,
                                           o.raw_expires_at,o.page_json
                                    FROM observations o JOIN tasks t ON t.id=o.task_id
                                    WHERE t.batch_id=? AND t.kind IN ('client','business_identity')
                                    ORDER BY o.id""", (batch_id,)):
        target = store.one("SELECT id FROM business_targets WHERE batch_id=? AND organization_id=?", (batch_id, observation["agency_id"]))
        if target is None or target["id"] not in active_ids or store.one("SELECT id FROM business_assessments WHERE target_id=? AND observation_id=? AND analyzer_version=?", (target["id"], observation["observation_id"], IDENTITY_VERSION)):
            continue
        page = _page_for_analysis(observation)
        _record_business_page(store, observation, page)
        updated += 1
    with store.transaction():
        if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)):
            store.db.execute("UPDATE batches SET state='paused' WHERE id=? AND state='complete'", (batch_id,))
    return {"observations_reanalyzed": updated, "identity_version": IDENTITY_VERSION, "network_calls": 0}


def run_business(store, batch_id, client=None, collector=collect_page, progress=print, stop_after=None):
    """Recherche Standard puis collecte bornée, réutilisation et checkpoints communs."""
    from .collection_schedule import checkpoint_limit, scheduled_collection
    initial = _business_batch(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    stop_after = checkpoint_limit(stop_after)
    imported = initial["config"].get("direct_discovery_kind") == "public-business-links-1"
    database = bool(initial["config"].get("database_discovery_kind"))
    firecrawl = initial["config"].get("search_provider") == "firecrawl"
    standard = not (imported or database or firecrawl)
    if imported:
        from .public_business_links import validate_child
        validate_child(store, batch_id)
    store.recover(batch_id)
    batch = _business_batch(store, batch_id)
    config = batch["config"]
    started = time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    processed, state, limit_reason = 0, "complete", None
    try:
        if time.monotonic() >= deadline:
            raise BudgetExceeded("Durée totale du lot d'entreprises atteinte")
        with store.transaction():
            store.db.execute("UPDATE batches SET active_started_at=?,state='running' WHERE id=?", (time.time(), batch_id))
        if standard and client is None:
            raise ProviderError("Identifiants API requis pour ce lot d'entreprises")
        # Ne pas payer une tâche neuve que le registre ne permettrait même pas
        # de consulter une fois. Une reprise déjà soumise garde ses derniers
        # appels disponibles pour disponibilité/récupération, sans resoumission.
        submitted = store.one("SELECT id FROM api_calls WHERE batch_id=? AND operation='search_submit' AND query=?", (batch_id, config["queries"][0])) if standard else None
        if standard and submitted is None:
            account = store.one("SELECT id FROM api_calls WHERE batch_id=? AND operation='account' AND query='account'", (batch_id,))
            required_calls = 3 + (0 if account else 1)
            if store.api_totals()["calls"] + required_calls > store.api_call_limit(batch_id):
                raise BudgetExceeded("Appels API restants insuffisants pour soumettre puis récupérer une recherche d'entreprises")
        if database:
            from .database_discovery import discover_database
            discover_database(store, batch_id, client, deadline, progress)
        elif firecrawl:
            from .firecrawl import load_discoveries
            load_discoveries(store, batch)
        elif standard:
            discover_agencies(store, batch_id, client, deadline, progress)
        _seed_businesses(store, batch_id)
        _cancel_excluded_pending(store, batch_id, business_report(store, batch_id)["excluded_targets"])
        from .parallel_collection import public_concurrency, run_pending_pages
        parallel = public_concurrency(store) if collector is collect_page else 1
        use_pool = collector is collect_page and (parallel > 1 or scheduled_collection())
        if use_pool:
            def complete_page(task, page):
                _record_business_page(store, task, page)
                with store.transaction():
                    store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?",
                                     (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))

            before_select, reservation_factory = None, None
            if imported:
                from .public_business_links import (
                    PublicBusinessReservation, cached_public_business_page, cancel_rejected_pending,
                )

                def before_select():
                    validate_child(store, batch_id)
                    cancel_rejected_pending(store, batch_id)

                cached_page = lambda task: cached_public_business_page(store, task, config)
                reservation_factory = PublicBusinessReservation
            else:
                cached_page = lambda task: _cached_page(store, task, config)
            processed = run_pending_pages(store, batch, deadline=deadline, progress=progress,
                                          cached_page=cached_page, completed=complete_page,
                                          concurrency=parallel, stop_after=stop_after,
                                          before_select=before_select, reservation_factory=reservation_factory)
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
        while not use_pool:
            if imported:
                from .public_business_links import cancel_rejected_pending
                validate_child(store, batch_id)
                cancel_rejected_pending(store, batch_id)
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if task is None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BudgetExceeded("Durée totale du lot d'entreprises atteinte")
            if imported:
                from .public_business_links import cached_public_business_page
                page = cached_public_business_page(store, task, config)
            else:
                page = _cached_page(store, task, config)
            get_count = store.one("SELECT COUNT(*) AS n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and get_count >= config["max_gets"]:
                raise BudgetExceeded("Budget GET du lot d'entreprises atteint")
            if task["attempts"] >= 2:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?", (now(), task["id"]))
                continue
            with store.transaction():
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress("[%s] entreprise %s" % (batch_id, task["url"]))
            if page is None:
                reservation = RequestReservation
                if imported:
                    from .public_business_links import PublicBusinessReservation
                    reservation = PublicBusinessReservation
                page = collector(task["url"], seconds=min(config["task_seconds"], remaining),
                                 max_requests=min(18, config["max_gets"] - get_count),
                                 before_request=reservation(str(store.path.resolve()), batch_id, task["id"]))
            _record_business_page(store, task, page)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
                break
    except AccountRateDeferred as error:
        state, limit_reason = "paused", str(error)
        progress(limit_reason)
    except (BudgetExceeded, ProviderError) as error:
        state, limit_reason = ("limited" if isinstance(error, BudgetExceeded) else "provider_error"), str(error)
        progress(limit_reason)
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    analyses = qualify_batch(store, batch_id)
    from .front import analyze_front_batch
    front = analyze_front_batch(store, batch_id)
    return {**store.summary(batch_id), "business": business_report(store, batch_id),
            "analyses_created": analyses["analyses_created"], "front_run": front, "limit_reason": limit_reason}
