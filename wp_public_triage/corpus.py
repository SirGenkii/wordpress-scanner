"""Vue globale du corpus, en lecture seule et sans fusion implicite d'identités.

Les lots sont des provenances, pas des copies du site. Les observations restent
datées et les décisions de chaque relation/contexte restent indépendantes.
"""
from __future__ import annotations

import json

from .business import business_report
from .business_review import business_site_anchors
from .qualification import qualification_report
from .review import _identifier, lists, site_review_data
from .site_reporting import _observed_order, site_report
from .storage import usd


ALL_BATCH = {"id": "all", "city": "Tous les sites", "source": "corpus", "config": {}}


def _active(claim):
    assessment = claim.get("automatic_assessment")
    return not assessment or assessment["state"] == "active"


def _relations(store):
    """Charger les vraies relations et toute leur histoire, sans HTML brut."""
    relations = {row["id"]: {**row, "claims": [], "reviews": [], "review": None}
                 for row in store.rows("""SELECT r.*,s.identity_key AS site,o.name AS agency_name,
                                                 a.identity_key AS agency_site
                                          FROM relations r LEFT JOIN sites s ON s.id=r.site_id
                                          JOIN organizations o ON o.id=r.agency_id
                                          JOIN sites a ON a.id=o.site_id ORDER BY r.id""")}
    assessments = {}
    for row in store.rows("SELECT * FROM claim_assessments ORDER BY id"):
        assessments[row["claim_id"]] = row
    for row in store.rows("""SELECT c.*,o.task_id,o.observed_at,t.batch_id FROM claims c
                              JOIN observations o ON o.id=c.observation_id
                              JOIN tasks t ON t.id=o.task_id ORDER BY c.id"""):
        row["data"] = json.loads(row.pop("data_json"))
        row["automatic_assessment"] = assessments.get(row["id"])
        relations[row["relation_id"]]["claims"].append(row)
    for row in store.rows("SELECT * FROM reviews ORDER BY id"):
        relation = relations[row["relation_id"]]
        relation["reviews"].append(row)
        relation["review"] = row
    for relation in relations.values():
        relation["active_claims_count"] = sum(_active(claim) for claim in relation["claims"])
        relation["automatic_state"] = "active" if relation["active_claims_count"] else "excluded_after_reanalysis"
    return list(relations.values())


def _claim_provenance(relation, claim):
    data = claim["data"]
    return {"channel": "agency_references", "batch_id": claim["batch_id"],
            "relation_id": relation["id"], "agency_id": relation["agency_id"],
            "claim_id": claim["id"], "observation_id": claim["observation_id"],
            "observed_at": claim["observed_at"], "source_url": data.get("source_url"),
            "url": data.get("url"), "active": _active(claim), "data": data,
            "automatic_assessment": claim["automatic_assessment"]}


def _context(store):
    batches, refreshes, observations = [], [], []
    business_contexts = {}
    for row in store.rows("SELECT * FROM batches ORDER BY rowid DESC"):
        row["config"] = json.loads(row.pop("config_json"))
        row["activity"] = row["config"].get("activity")
        batch_id = row["id"]
        observations.extend({**item, "source_batch_id": batch_id}
                            for item in qualification_report(store, batch_id)["observations"])
        if row["source"] in {"refresh", "front_check", "browser", "path_check"}:
            refreshes.append({**row, "site_count": len(row["config"].get("refresh_selections", []))})
        else:
            batches.append(row)
        if row["source"] != "business":
            continue
        report = business_report(store, batch_id)
        # Les anciennes exclusions restent consultables si le même site entre
        # dans le corpus par une autre source, sans le réintroduire à elles seules.
        all_targets = {**report, "targets": report["targets"] + report["excluded_targets"]}
        for anchor in business_site_anchors(store, all_targets):
            target = {**anchor["business"], "batch_id": batch_id,
                      "city": row["city"], "activity": report["activity"],
                      "sources": anchor["sources"]}
            business_contexts.setdefault(anchor["site_id"], []).append(target)
    return batches, refreshes, observations, business_contexts


def _summary_observations(store, observations):
    """Une copie de cache prouvée n'est pas une nouvelle visite non analysée.

    Ne pas emprunter une analyse à une ancienne visite : seuls les liens de
    réutilisation explicites, avec mêmes URL, date et empreinte, sont éligibles.
    L'observation source et l'analyse gardent leurs propres identifiants.
    """
    # Le HTML brut peut occuper plusieurs gigaoctets. Résoudre uniquement les
    # copies sans analyse, par leur clé primaire, au lieu de scanner tous les
    # corps conservés à chaque lecture du corpus. Le cache inclut les absences.
    origins = {}

    def origin_id(observation_id):
        if observation_id not in origins:
            saved = store.one("""SELECT json_extract(page_json,'$.reused_observation_id') AS origin
                                 FROM observations WHERE id=?""", (observation_id,))
            origins[observation_id] = saved["origin"] if saved else None
        return origins[observation_id]

    by_id = {row["observation_id"]: row for row in observations if row["observation_id"] is not None}
    result = []
    for row in observations:
        if row.get("result") is not None or not row.get("observation_sha256"):
            result.append(row)
            continue
        source = row
        visited = set()
        while source.get("observation_id") is not None and source["observation_id"] not in visited:
            reused_id = origin_id(source["observation_id"])
            if reused_id is None:
                break
            visited.add(source["observation_id"])
            origin = by_id.get(reused_id)
            if not origin or any(row.get(key) != origin.get(key) for key in ("url", "observed_at", "observation_sha256")) or not row.get("observation_sha256"):
                break
            source = origin
            if source.get("result") is not None:
                break
        if row.get("result") is None and source is not row and source.get("result") is not None:
            row["duplicate_cached_observation_of"] = source["observation_id"]
        else:
            result.append(row)
    return result


def _wordpress_history(sites):
    """Conserver les observations WordPress antérieures sans affirmer l'état actuel.

    Fonction pure : seules les analyses datées portant explicitement WordPress
    detected/probable alimentent l'historique ; aucune panne ou absence ne le fait.
    """
    enriched = []
    for site in sites:
        observations = []
        seen = set()
        for row in sorted(site["technical_observations"], key=_observed_order):
            cms = (row.get("result") or {}).get("cms", {})
            if (row.get("observation_id") is None or row["observation_id"] in seen
                    or cms.get("name") != "WordPress" or cms.get("state") not in {"detected", "probable"}):
                continue
            seen.add(row["observation_id"])
            observations.append({"observation_id": row["observation_id"], "observed_at": row["observed_at"],
                                 "url": row["url"], "state": cms["state"], "evidence": cms.get("evidence", [])})
        latest = observations[-1] if observations else {}
        current = site["cms"].get("name") == "WordPress" and site["cms"].get("state") in {"detected", "probable"}
        enriched.append({**site, "wordpress_history": {"state": latest.get("state", "not_observed"),
                                                       "observed_at": latest.get("observed_at"),
                                                       "observations": observations, "current": current}})
    return enriched


def _build(store):
    batches, refreshes, observations, business_contexts = _context(store)
    relations = _relations(store)
    direct_sites = []
    for site_id, contexts in business_contexts.items():
        eligible = [target for target in contexts if target["eligible"]]
        if not eligible:
            continue
        # Le premier contexte actif est le plus récent dans l'ordre des lots.
        # C'est un choix d'affichage ; tous les contextes sont conservés plus bas.
        direct_sites.append({"site_id": site_id, "site": eligible[0]["site"],
                             "business": eligible[0],
                             "sources": sorted({url for target in eligible for url in target["sources"]}),
                             "reviews": []})
    # Réutiliser l'agrégation technique de la vue par lot. Le marqueur temporaire
    # ne modifie aucune claim réelle ni sa provenance ; seules les copies passent
    # ce filtre de présentation prévu pour un lot unique.
    projected_relations = [{**relation, "claims": [{**claim, "batch_id": "all"}
                                                   for claim in relation["claims"]]}
                           for relation in relations]
    sites = site_report(projected_relations, _summary_observations(store, observations), "all", direct_sites)
    for site in sites:
        site_id = site["site_id"]
        site["technical_observations"] = sorted([row for row in observations if row["site"] == site["site"]], key=_observed_order)
        real_relations = [relation for relation in relations if relation["site_id"] == site_id]
        contexts = business_contexts.get(site_id, [])
        eligible = [target for target in contexts if target["eligible"]]
        claims = [(relation, claim) for relation in real_relations for claim in relation["claims"]]
        active_claims = [(relation, claim) for relation, claim in claims if _active(claim)]
        review = site_review_data(store, site_id)
        relation_reviews = [{"relation_id": relation["id"], "agency_id": relation["agency_id"], **relation["review"]}
                            for relation in real_relations if relation["review"]]
        business_reviews = {target["review"]["id"]: target["review"] for target in contexts if target["review"]}
        reviews = relation_reviews + [{**row, "review_channel": "business"} for row in business_reviews.values()]
        decisions = {row["decision"] for row in reviews}
        provenance = [_claim_provenance(relation, claim) for relation, claim in claims]
        for target in contexts:
            provenance.extend({"channel": "business", "batch_id": target["batch_id"],
                               "target_id": target["target_id"], "discovery_id": row["id"],
                               "api_call_id": row.get("api_call_id"),
                               "source": row["source"], "query": row["query"],
                               "observed_at": row["observed_at"], "url": row["url"],
                               "active": target["eligible"] and row["automatic_selection"] == "business_candidate",
                               "automatic_selection": row["automatic_selection"], "data": row["data"]}
                              for row in target["discoveries"])
        source = next((row for row in site["technical_observations"]
                       if row["observation_id"] == site["observation_id"]), {})
        channels = (["agency_references"] if active_claims else []) + (["business"] if eligible else [])
        historical_batches = {claim["batch_id"] for _, claim in claims} | {target["batch_id"] for target in contexts}
        provenance_batches = {claim["batch_id"] for _, claim in active_claims} | {target["batch_id"] for target in eligible}
        all_sources = set(site["sources"])
        all_sources.update(claim["data"]["source_url"] for _, claim in claims if claim["data"].get("source_url"))
        all_sources.update(url for target in contexts for url in target["sources"])
        agencies = {relation["agency_id"]: {"id": relation["agency_id"], "name": relation["agency_name"],
                                             "site": relation["agency_site"]} for relation in real_relations}
        site.update(scope="global_corpus", sources=sorted(all_sources), provenances=provenance,
                    provenance_batch_ids=sorted(provenance_batches), historical_batch_ids=sorted(historical_batches),
                    observation_source_batch_id=source.get("source_batch_id"),
                    discovery_channels=channels, discovery_channel="mixed" if len(channels) > 1 else channels[0],
                    ambiguous_showcase=site["reference_state"] != "candidate",
                    reviews=reviews, human_decision=next(iter(decisions)) if len(decisions) == 1 else "mixed" if decisions else "not_reviewed",
                    lists=review["lists"], notes_count=len(review["notes"]),
                    agencies=[agencies[key] for key in sorted(agencies)], business_contexts=contexts)
    sites = _wordpress_history(sites)
    totals = store.api_totals()
    state = {"batch": {**ALL_BATCH, "config": {}}, "batches": batches, "sites": sites, "lists": lists(store),
             "refreshes": refreshes, "api_global": {**totals, **store.api_budget_status(),
                                                      "committed_usd": usd(totals["committed_microusd"])}}
    return state, relations


def corpus_snapshot(store):
    """Une ligne par site_id actif ou showcase ambigu ; aucun appel ni écriture.

    Un rôle d'agence seul et une ancienne sélection d'annuaire ne sont pas des
    prospects. Une décision humaine rejetée demeure visible, sans suppression.
    Les variantes www et les alias observés ne sont jamais fusionnés ici.
    """
    return _build(store)[0]


def corpus_site_detail(store, site_id):
    """Preuves et décisions réelles de tous les lots pour cette identité exacte."""
    _identifier(site_id, "site")
    state, relations = _build(store)
    site = next((row for row in state["sites"] if row["site_id"] == site_id), None)
    if site is None:
        raise ValueError("Site absent du corpus sélectionné")
    review = site_review_data(store, site_id)
    return {"site": site, "relations": [row for row in relations if row["site_id"] == site_id],
            "business": site.get("business"), "business_contexts": site["business_contexts"],
            "lists": review["lists"], "notes": review["notes"],
            "technical_observations": site["technical_observations"]}


def corpus_report(store):
    """Charger une fois la vue globale et ses preuves pour un export."""
    state, relations = _build(store)
    grouped = {}
    for relation in relations:
        grouped.setdefault(relation["site_id"], []).append(relation)
    details = []
    for site in state["sites"]:
        review = site_review_data(store, site["site_id"])
        details.append({"site": site, "relations": grouped.get(site["site_id"], []),
                        "business_contexts": site["business_contexts"],
                        "lists": review["lists"], "notes": review["notes"],
                        "technical_observations": site["technical_observations"]})
    return {**state, "details": details}
