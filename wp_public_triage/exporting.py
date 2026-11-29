"""Exports inertes et atomiques, avec le graphe de provenance complet."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import tempfile

from .storage import now, usd
from .discovery import discovery_assessment, discovery_selection
from .qualification import qualification_report
from .site_reporting import site_report
from .review import site_review_data
from .business_review import business_site_anchors


def safe_cell(value):
    text = str(value if value is not None else "")
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def export_corpus(store, output):
    """Exporter les identités uniques, preuves et sous-listes WordPress sans collecte."""
    from .dashboard import sites_csv
    from .corpus import corpus_report
    from .front import attach_front
    from .browsing import attach_browser
    from .paths import attach_paths
    state = corpus_report(store)
    attach_front(store, state)
    attach_browser(store, state)
    attach_paths(store, state)
    output = Path(output)
    atomic_write(output / "sites.csv", sites_csv(state))
    counts = {}
    for status, filename in (("detected", "wordpress.csv"), ("probable", "wordpress-probable.csv")):
        sites = [site for site in state["sites"] if site["cms"].get("name") == "WordPress"
                 and site["cms"]["state"] == status and site["reference_state"] == "candidate"]
        atomic_write(output / filename, sites_csv({**state, "sites": sites}))
        counts[status] = len(sites)
    history = [site for site in state["sites"] if site.get("wordpress_history", {}).get("observations")
               and site["reference_state"] == "candidate"]
    atomic_write(output / "wordpress-history.csv", sites_csv({**state, "sites": history}))
    counts["historical"] = len(history)
    # Le détail contient les vraies relations et décisions, pas les seuls domaines.
    atomic_write(output / "corpus.json", json.dumps(state, ensure_ascii=False, indent=2))
    summary = {"generated_at": now(), "sites": len(state["sites"]), "wordpress": counts,
               "api_global": state.get("api_global"), "network_calls": 0}
    atomic_write(output / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def batch_report(store, batch_id):
    batch_source = store.batch(batch_id)["source"]
    is_business = batch_source == "business"
    is_observation = batch_source in {"refresh", "front_check", "browser", "path_check"}
    tasks = store.rows("SELECT * FROM tasks WHERE batch_id=? ORDER BY id", (batch_id,))
    observations = []
    agencies = []
    for row in store.rows("SELECT * FROM observations ORDER BY id"):
        page = json.loads(row.pop("page_json"))
        page.pop("text", None)
        page.pop("location", None)
        row["page"] = page
        row["extraction"] = json.loads(row.pop("extraction_json"))
        observations.append(row)
    for agency in store.rows("SELECT org.*,s.identity_key AS site FROM organizations org JOIN sites s ON s.id=org.site_id WHERE org.id IN (SELECT agency_id FROM tasks WHERE batch_id=?) ORDER BY org.id", (batch_id,)):
        agency["wordpress_evidence"] = []
        agency["location_evidence"] = []
        task_ids = {t["id"] for t in tasks if t["agency_id"] == agency["id"] and t["kind"] != "client"}
        for obs in observations:
            if obs["task_id"] in task_ids:
                for key in ("wordpress_evidence", "location_evidence"):
                    agency[key].extend({**e, "observation_id": obs["id"], "source_url": obs["page"].get("final_url"),
                                        "observed_at": obs["observed_at"]} for e in obs["extraction"].get(key, []))
        agency["offering_state"] = "observed" if agency["wordpress_evidence"] else "not_observed"
        agency["location_state"] = "address_observed" if any(e.get("kind") == "address" for e in agency["location_evidence"]) else "unconfirmed"
        agency["geography_policy"] = store.batch(batch_id)["config"].get("geography_policy", "observed_address")
        agency["search_city"] = store.batch(batch_id)["city"]
        agencies.append(agency)
    if is_business or is_observation:
        agencies = []
    relations = []
    for relation in store.rows("SELECT r.*,s.identity_key AS site FROM relations r LEFT JOIN sites s ON s.id=r.site_id WHERE r.id IN (SELECT c.relation_id FROM claims c JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?) ORDER BY r.id", (batch_id,)):
        relation["review"] = store.one("SELECT * FROM reviews WHERE relation_id=? ORDER BY id DESC LIMIT 1", (relation["id"],))
        relation["reviews"] = store.rows("SELECT * FROM reviews WHERE relation_id=? ORDER BY id", (relation["id"],))
        relation["claims"] = []
        # Toutes les provenances antérieures du site et de l'agence restent consultables.
        for claim in store.rows("SELECT c.*,o.task_id,o.observed_at,t.batch_id FROM claims c JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id WHERE c.relation_id=? ORDER BY c.id", (relation["id"],)):
            claim["data"] = json.loads(claim.pop("data_json"))
            claim["automatic_assessment"] = store.one("SELECT * FROM claim_assessments WHERE claim_id=? ORDER BY id DESC LIMIT 1", (claim["id"],))
            relation["claims"].append(claim)
        relation["active_claims_count"] = sum(not c["automatic_assessment"] or c["automatic_assessment"]["state"] == "active" for c in relation["claims"])
        relation["automatic_state"] = "active" if relation["active_claims_count"] else "excluded_after_reanalysis"
        relations.append(relation)
    discoveries = store.rows("SELECT * FROM discoveries ORDER BY id")
    for item in discoveries:
        item["data"] = json.loads(item.pop("data_json"))
        if store.batch(item["batch_id"])["source"] == "business":
            from .business import business_selection
            item["automatic_selection"] = business_selection(item["data"])
        else:
            item["automatic_selection"] = discovery_selection(item["data"])
            item["automatic_assessment"] = discovery_assessment(item["data"])
    edges = store.rows("SELECT * FROM task_edges ORDER BY id")
    for edge in edges:
        edge["evidence"] = json.loads(edge.pop("evidence_json"))
    calls = store.rows("SELECT id,batch_id,operation,query,created_at,state,reserved_microusd,actual_microusd,result_json,error FROM api_calls ORDER BY id")
    for call in calls:
        call["result"] = json.loads(call.pop("result_json")) if call["result_json"] else None
    summary = store.summary(batch_id)
    summary["api_global"]["committed_usd"] = usd(summary["api_global"]["committed_microusd"])
    summary["relations_accepted"] = sum(bool(r["review"] and r["review"]["decision"] == "accepted") for r in relations)
    qualification = qualification_report(store, batch_id)
    summary["qualification"] = qualification["summary"]
    business = None
    direct_sites = []
    if is_business:
        from .business import business_report
        business = business_report(store, batch_id)
        direct_sites = business_site_anchors(store, business)
    sites = site_report(relations, qualification["observations"], batch_id, direct_sites)
    if is_observation:
        # These jobs add observations, never agency/client claims. Their site
        # cards are the selected current corpus context, with genuine source
        # relations retaining their original batch IDs (including exclusions).
        from .corpus import _relations, corpus_snapshot
        selected_ids = {row["site_id"] for row in store.batch(batch_id)["config"]["refresh_selections"]}
        relations = [row for row in _relations(store) if row["site_id"] in selected_ids]
        sites = [{**row, "scope": "selected_corpus_context"}
                 for row in corpus_snapshot(store)["sites"] if row["site_id"] in selected_ids]
    for site in sites:
        review = site_review_data(store, site["site_id"])
        site.update(lists=review["lists"], notes=review["notes"])
    from .front import front_report, attach_front
    from .browsing import browser_report, attach_browser
    front = front_report(store, batch_id)
    attach_front(store, {"sites": sites})
    attach_browser(store, {"sites": sites}, batch_id if batch_source == "browser" else None)
    browser = browser_report(store, batch_id if batch_source == "browser" else None)
    summary["front"] = front["summary"]
    return {"version": "0.7.0", "generated_at": now(), "summary": summary, "front": front, "browser": browser,
            "agencies": agencies, "relations": relations, "sites": sites,
            "qualification": qualification, "business": business,
            "provenance": {"discoveries": discoveries, "tasks": store.rows("SELECT * FROM tasks ORDER BY id"),
                           "task_edges": edges, "observations": observations, "api_calls": calls,
                           "aliases": store.rows("SELECT * FROM aliases ORDER BY id"),
                           "extraction_history": store.rows("SELECT * FROM extraction_history ORDER BY id"),
                           "claim_assessments": store.rows("SELECT * FROM claim_assessments ORDER BY id")},
            "limitations": ["Une référence est une revendication publiée, pas une preuve de maintenance actuelle.",
                            "Les décisions humaines restent distinctes des propositions automatiques.",
                            "Ciblage moteur France et ville dans la requête ; implantation vérifiée séparément.",
                            "Découverte HTML sans JavaScript ; tout rendu navigateur éventuel reste une observation distincte, bornée et datée.",
                            "Aucune analyse de sécurité ni sollicitation commerciale n'est exécutée.",
                            *(["Les fiches sélectionnées décrivent le contexte du corpus à l'export ; qualification/front/browser conservent séparément les observations datées de ce contrôle."] if is_observation else [])]}


def export_batch(store, batch_id, output):
    if store.batch(batch_id)["source"] == "path_check":
        from .paths import export_path_report
        return export_path_report(store, batch_id, output)
    report = batch_report(store, batch_id)
    output = Path(output)
    atomic_write(output / "corpus.json", json.dumps(report, ensure_ascii=False, indent=2))
    agency_stream = io.StringIO(newline="")
    agency_writer = csv.writer(agency_stream)
    agency_writer.writerow(["agence_id", "nom_observe", "site", "offre_wordpress", "implantation_zone_recherche", "sources_offre", "sources_implantation", "zone_recherche", "politique_geographique"])
    for agency in report["agencies"]:
        agency_writer.writerow([safe_cell(v) for v in [agency["id"], agency["name"], agency["site"], agency["offering_state"], agency["location_state"],
                              "; ".join(sorted({e["source_url"] for e in agency["wordpress_evidence"] if e.get("source_url")})),
                              "; ".join(sorted({e["source_url"] for e in agency["location_evidence"] if e.get("source_url")})),
                              agency["search_city"], agency["geography_policy"]]])
    atomic_write(output / "agencies.csv", "\ufeff" + agency_stream.getvalue())
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["relation_id", "agence_id", "agence_site", "site", "decision_humaine", "nature_revendiquee", "url_client_exacte", "source", "date", "ancre", "contexte", "etat_automatique", "natures_revendiquees"])
    agency_sites = {agency["id"]: agency["site"] for agency in report["agencies"]}
    for relation in report["relations"]:
        for claim in relation["claims"]:
            if claim["automatic_assessment"] and claim["automatic_assessment"]["state"] != "active":
                continue
            data = claim["data"]
            writer.writerow([safe_cell(v) for v in [relation["id"], relation["agency_id"], agency_sites.get(relation["agency_id"], ""), relation["site"],
                              relation["review"]["decision"] if relation["review"] else "not_reviewed",
                              data.get("relationship_kind"), data.get("url"), data.get("source_url"),
                              claim["observed_at"], data.get("anchor"), data.get("context"), data.get("state"), "; ".join(data.get("relationship_kinds") or [data.get("relationship_kind") or "portfolio_claim"])]])
    atomic_write(output / "references.csv", "\ufeff" + stream.getvalue())
    site_stream = io.StringIO(newline="")
    site_writer = csv.writer(site_stream)
    site_writer.writerow(["lot", "site_id", "site", "etat_reference", "agences", "relations", "decision_humaine",
                          "cms_etat", "cms", "indices_technologiques_locaux", "indices_technologiques_externes", "etat_public", "couverture", "statut_http",
                          "url_observee", "date_observation", "date_analyse", "version_analyse", "sources",
                          "canal", "entreprise_observee", "identite_etat", "activite_etat", "implantation_etat"])
    for site in report["sites"]:
        site_writer.writerow([safe_cell(value) for value in [
            site["batch_id"], site["site_id"], site["site"], site["reference_state"],
            "; ".join(agency_sites.get(agency, str(agency)) for agency in site["agency_ids"]),
            "; ".join(str(relation) for relation in site["relation_ids"]), site["human_decision"],
            site["cms"]["state"], site["cms"].get("name"), "; ".join(site["technologies"]),
            "; ".join(site["external_technology_hints"]),
            site["public_state"]["state"], site["public_state"].get("coverage"), site["public_state"].get("status"),
            site["observed_url"], site["observed_at"], site["analyzed_at"], site["analyzer_version"],
            "; ".join(site["sources"]),
            site.get("discovery_channel", "agency_references"),
            site.get("business", {}).get("qualification", {}).get("name"),
            site.get("business", {}).get("qualification", {}).get("identity_state"),
            site.get("business", {}).get("qualification", {}).get("activity_state"),
            site.get("business", {}).get("qualification", {}).get("location_state"),
        ]])
    atomic_write(output / "sites.csv", "\ufeff" + site_stream.getvalue())
    atomic_write(output / "summary.json", json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return report["summary"]
