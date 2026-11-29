"""Vues métier : distinguer fin de traitement et recette du parcours réel."""
import json
from collections import Counter

from .discovery import discovery_selection
from .storage import usd
from .qualification import qualification_report


def batch_summary(store, batch_id):
    result = store.counts(batch_id)
    result["api_global"]["committed_usd"] = usd(result["api_global"]["committed_microusd"])
    costs = store.one("SELECT COALESCE(SUM(actual_microusd),0) AS confirmed, COALESCE(SUM(CASE WHEN actual_microusd IS NULL THEN reserved_microusd ELSE 0 END),0) AS uncertain FROM api_calls")
    result["api_global"]["confirmed_usd"] = usd(costs["confirmed"])
    result["api_global"]["reserved_unknown_usd"] = usd(costs["uncertain"])
    if result["batch"]["source"] == "business":
        from .business import business_report, business_selection
        from .business_review import business_review_history
        businesses = business_report(store, batch_id)
        qualified, reviewed = set(), set()
        for target in businesses["targets"]:
            data = target.get("qualification", target)
            if (data.get("qualified") and data.get("identity_state") == "observed" and data.get("activity_state") == "observed"
                    and data.get("location_state") == "address_observed"):
                qualified.add(target["site_id"])
                history = business_review_history(store, target["target_id"])
                if history and history[-1]["decision"] == "accepted":
                    reviewed.add(target["site_id"])
        real = store.one("SELECT a.id FROM api_calls a JOIN discoveries d ON d.api_call_id=a.id WHERE d.batch_id=? AND d.source='dataforseo' AND a.operation='search_result' AND a.state='done' LIMIT 1", (batch_id,))
        result.update(agencies=0, historical_relations=result["relations"], relations=0,
                      processing_finished=result["batch"]["state"] == "complete",
                      candidate_business_sites=len(businesses["targets"]), qualified_businesses=len(qualified),
                      candidate_client_sites=0, ambiguous_site_candidates=0, unresolved_references=0,
                      discovery_selection=dict(Counter(business_selection(json.loads(r["data_json"])) for r in store.rows("SELECT data_json FROM discoveries WHERE batch_id=?", (batch_id,)))),
                      business=businesses["summary"], qualification=qualification_report(store, batch_id)["summary"],
                      acceptance={"met": bool(real and reviewed), "qualified_businesses": len(qualified),
                                  "reviewed_sites": len(reviewed), "geography_policy": "observed_address",
                                  "meaning": "Identité, activité et adresse dans la zone sourcées, découverte réelle et revue humaine distincte. Ne certifie pas une identité juridique ni un besoin de réparation."})
        return result
    selections = Counter(discovery_selection(json.loads(row["data_json"])) for row in store.rows("SELECT data_json FROM discoveries WHERE batch_id=?", (batch_id,)))
    result["discovery_selection"] = dict(selections)
    evidence = {}
    for row in store.rows("SELECT t.agency_id,t.kind,t.state,t.url,o.extraction_json FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=?", (batch_id,)):
        if row["kind"] == "client":
            continue
        data = json.loads(row["extraction_json"])
        flags = evidence.setdefault(row["agency_id"], {"offering": False, "address": False})
        flags["offering"] |= bool(data.get("wordpress_evidence"))
        flags["address"] |= any(e.get("kind") == "address" for e in data.get("location_evidence", []))
    geography_policy = result["batch"]["config"].get("geography_policy", "observed_address")
    qualified = {agency for agency, flags in evidence.items()
                 if flags["offering"] and (geography_policy == "search_relevance" or flags["address"])}
    observed = {row["url"] for row in store.rows("SELECT url FROM tasks WHERE batch_id=? AND kind='client' AND state='done'", (batch_id,))}
    accepted = store.rows("SELECT r.id,r.agency_id,r.site_id FROM relations r JOIN reviews v ON v.id=(SELECT MAX(id) FROM reviews WHERE relation_id=r.id) WHERE v.decision='accepted'")
    reviewed_sites = set()
    for relation in accepted:
        if relation["agency_id"] not in qualified or relation["site_id"] is None:
            continue
        for row in store.rows("SELECT data_json FROM claims c WHERE relation_id=? AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'", (relation["id"],)):
            claim = json.loads(row["data_json"])
            if (claim.get("fetch_url") or claim.get("url")) in observed and not claim.get("partial_source"):
                reviewed_sites.add(relation["site_id"])
    real_search = store.one("SELECT a.id FROM api_calls a JOIN discoveries d ON d.api_call_id=a.id WHERE d.batch_id=? AND d.source='dataforseo' AND a.operation IN ('search','search_result') AND a.state='done' LIMIT 1", (batch_id,))
    # Les anciens lots peuvent avoir un appel réussi mais aucun résultat organique.
    if not real_search and result["batch"]["source"] == "dataforseo":
        real_search = store.one("SELECT id FROM api_calls WHERE batch_id=? AND operation IN ('search','search_result') AND state='done' LIMIT 1", (batch_id,))
    result["processing_finished"] = result["batch"]["state"] == "complete"
    result["agencies_with_wordpress_offering"] = sum(flags["offering"] for flags in evidence.values())
    result["agencies_with_address"] = sum(flags["address"] for flags in evidence.values())
    active = store.rows("SELECT c.relation_id,r.site_id,c.data_json FROM claims c JOIN relations r ON r.id=c.relation_id JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'", (batch_id,))
    candidate_sites, ambiguous_sites, unresolved = set(), set(), set()
    for claim in active:
        data = json.loads(claim["data_json"])
        if claim["site_id"] is None:
            unresolved.add(claim["relation_id"])
        elif data.get("state") == "candidate":
            candidate_sites.add(claim["site_id"])
        else:
            ambiguous_sites.add(claim["site_id"])
    result["historical_relations"] = result["relations"]
    result["relations"] = len({claim["relation_id"] for claim in active})
    result["candidate_client_sites"] = len(candidate_sites)
    result["ambiguous_site_candidates"] = len(ambiguous_sites - candidate_sites)
    result["unresolved_references"] = len(unresolved)
    result["acceptance"] = {
        "qualified_agencies": len(qualified), "reviewed_sites": len(reviewed_sites),
        "geography_policy": geography_policy,
        "met": bool(qualified and reviewed_sites and real_search and result["batch"]["source"] in {"dataforseo", "extension"}),
        "meaning": "Offre WordPress sourcée, provenance de recherche, référence revue et page cible observable ; adresse dans la zone requise seulement par la politique observed_address. Ne certifie ni propriété ni maintenance.",
    }
    result["qualification"] = qualification_report(store, batch_id)["summary"]
    return result
