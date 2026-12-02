"""Vue par identité de site, sans perdre les relations ni les observations sources."""
from datetime import datetime, timezone
from collections import defaultdict


def _observed_order(row):
    try:
        date = datetime.fromisoformat(row.get("observed_at") or "")
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        date = datetime.min.replace(tzinfo=timezone.utc)
    return date, row.get("observation_id") or 0


def site_report(relations, observations, batch_id, direct_sites=()):
    """Une ligne par site du lot ; aucune fusion implicite de domaines ou d'alias.

    La collecte la plus récente prime pour chaque URL. Un blocage récent ne
    devient donc pas une détection positive ancienne. Des CMS contradictoires
    sur des URL distinctes du site restent visibles comme ambiguïté.
    """
    sites = {}
    for direct in direct_sites:
        sites[direct["site_id"]] = {
            "site_id": direct["site_id"], "site": direct["site"],
            "batch_id": batch_id, "scope": "batch_observations",
            "reference_state": "candidate", "discovery_channel": "business",
            "agency_ids": set(), "relation_ids": [], "reviews": direct.get("reviews", []),
            "claim_ids": [], "sources": set(direct.get("sources", [])), "business": direct["business"],
        }
    for relation in relations:
        if relation.get("site_id") is None:
            continue
        claims = [claim for claim in relation["claims"]
                  if claim["batch_id"] == batch_id
                  and (not claim.get("automatic_assessment")
                       or claim["automatic_assessment"]["state"] == "active")]
        if not claims:
            continue
        site = sites.setdefault(relation["site_id"], {
            "site_id": relation["site_id"], "site": relation["site"],
            "batch_id": batch_id, "scope": "batch_observations",
            "reference_state": "ambiguous", "agency_ids": set(),
            "relation_ids": [], "reviews": [], "claim_ids": [], "sources": set(),
        })
        if any(claim["data"].get("state") == "candidate" for claim in claims):
            site["reference_state"] = "candidate"
        site["agency_ids"].add(relation["agency_id"])
        site["relation_ids"].append(relation["id"])
        if relation.get("review"):
            site["reviews"].append({"relation_id": relation["id"],
                                    "agency_id": relation["agency_id"], **relation["review"]})
        site["claim_ids"].extend(claim["id"] for claim in claims)
        site["sources"].update(claim["data"]["source_url"] for claim in claims
                               if claim["data"].get("source_url"))
    observations_by_site = defaultdict(list)
    for row in observations:
        observations_by_site[row["site"]].append(row)
    for site in sites.values():
        site["agency_ids"] = sorted(site["agency_ids"])
        site["sources"] = sorted(site["sources"])
        decisions = {review["decision"] for review in site["reviews"]}
        site["human_decision"] = (next(iter(decisions)) if len(decisions) == 1
                                  else "mixed" if decisions else "not_reviewed")
        rows = sorted(observations_by_site.get(site["site"], []), key=_observed_order)
        site["technical_observations"] = rows
        latest_per_url = {}
        for row in rows:
            latest_per_url[row["url"]] = row
        latest = rows[-1] if rows else None
        result = (latest or {}).get("result") or {}
        site["observation_id"] = (latest or {}).get("observation_id")
        site["observed_url"] = result.get("source_url") or (latest or {}).get("url")
        site["observed_at"] = (latest or {}).get("observed_at")
        site["analyzed_at"] = (latest or {}).get("analyzed_at")
        site["analyzer_version"] = result.get("analyzer_version")
        site["title"] = result.get("title", "")
        site["cms"] = result.get("cms") or {"state": "unknown", "name": None, "candidates": [], "evidence": []}
        site["public_state"] = result.get("public_state") or {
            "state": "not_analyzed" if latest and latest.get("observation_id") else "not_observed",
            "status": None, "coverage": "none", "reason": "Aucune analyse technique disponible",
        }
        names = set()
        for row in latest_per_url.values():
            cms = (row.get("result") or {}).get("cms", {})
            if cms.get("state") in {"detected", "probable"} and cms.get("name"):
                names.add(cms["name"])
            elif cms.get("state") == "ambiguous":
                names.update(cms.get("candidates", []))
        if len(names) > 1:
            site["cms"] = {"state": "ambiguous", "name": None, "candidates": sorted(names),
                           "evidence": [e for row in latest_per_url.values()
                                        for e in (row.get("result") or {}).get("cms", {}).get("evidence", [])]}
        components = [tech for row in latest_per_url.values()
                      for tech in (row.get("result") or {}).get("technologies", [])]
        site["technologies"] = sorted({tech["name"] for tech in components
                                       if any(e.get("scope") in {"local", "declared"} for e in tech.get("evidence", []))})
        site["external_technology_hints"] = sorted({tech["name"] for tech in components
                                                   if any(e.get("scope") == "external" for e in tech.get("evidence", []))})
    return sorted(sites.values(), key=lambda site: site["site"])
