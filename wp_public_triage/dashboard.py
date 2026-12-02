"""Vues locales de revue : provenance du lot et actualisations explicites datées."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict

from .exporting import batch_report, safe_cell
from .qualification import qualification_report
from .review import lists, site_review_data
from .site_reporting import site_report
from .business_review import business_site_anchors
from .front import attach_front
from .browsing import attach_browser


def _batch_context(store, batch_id=None):
    batches = store.rows("SELECT id,city,source,state,created_at,config_json FROM batches WHERE source NOT IN ('refresh','front_check','browser','path_check') ORDER BY rowid DESC")
    for row in batches:
        config = json.loads(row.pop("config_json"))
        row["activity"] = config.get("activity")
    if not batch_id:
        selected = store.one("SELECT b.id FROM batches b WHERE b.source NOT IN ('refresh','front_check','browser','path_check') AND (EXISTS (SELECT 1 FROM tasks t JOIN observations o ON o.task_id=t.id JOIN claims c ON c.observation_id=o.id WHERE t.batch_id=b.id) OR EXISTS(SELECT 1 FROM business_targets bt WHERE bt.batch_id=b.id)) ORDER BY b.rowid DESC LIMIT 1")
        batch_id = selected["id"] if selected else batches[0]["id"] if batches else None
    return batches, store.batch(batch_id) if batch_id else None


def revision(store):
    """Cheap change marker for CLI work, analyses and owner edits; no page bodies."""
    tables = ("sites", "claims", "claim_assessments", "observations", "technical_analyses",
              "front_analyses", "browser_observations", "browser_analyses", "path_analyses", "reviews",
              "business_reviews", "business_assessments", "site_lists", "site_list_members", "site_notes")
    counts = {table: store.one("SELECT COUNT(*) n,MAX(rowid) last FROM " + table) for table in tables}
    batches = store.rows("SELECT id,state,elapsed_seconds,active_started_at FROM batches ORDER BY rowid")
    hunts = store.rows("SELECT key,value FROM metadata WHERE key LIKE 'hunt:%' ORDER BY key")
    return hashlib.sha256(json.dumps([counts, batches, hunts], sort_keys=True).encode()).hexdigest()[:24]


def _hunt_progress(store):
    values = [json.loads(row["value"]) for row in store.rows("SELECT value FROM metadata WHERE key LIKE 'hunt:%'")]
    if not values:
        return None
    hunt = max(values, key=lambda row: (row.get("created_at", ""), row.get("id", "")))
    return {"id": hunt["id"], "state": hunt["state"], "target": hunt["config"]["target"],
            "updated_at": hunt.get("updated_at"), "summary": hunt.get("last_inventory_summary"),
            "counted_at": hunt.get("last_inventory_at"), "qualified_site_ids": hunt.get("last_inventory_site_ids", []),
            "stop_reason": hunt.get("stop_reason"), "completed_actions": len(hunt.get("actions", []))}


def snapshot(store, batch_id=None, *, compact=False):
    # One read snapshot keeps the change marker aligned with all displayed facts,
    # even when a collector commits while the response is being assembled.
    opened = not store.db.in_transaction
    if opened:
        store.db.execute("BEGIN")
    try:
        result = _snapshot(store, batch_id, compact=compact)
        if compact:
            _attach_compact_paths(store, result)
        else:
            from .paths import attach_paths
            attach_paths(store, result)
        result["hunt"] = _hunt_progress(store)
        qualified = set((result["hunt"] or {}).get("qualified_site_ids", []))
        for site in result.get("sites", []):
            site["hunt_qualified"] = site["site_id"] in qualified
        result["revision"] = revision(store)
    except BaseException:
        if opened:
            store.db.rollback()
        raise
    if opened:
        store.db.commit()
    return result


def compact_snapshot(store, batch_id=None):
    """Project list facts only; details and exports retain the complete snapshot.

    Use the same aggregation and read transaction as the full view so aliases,
    human decisions, unknown states and dated WordPress evidence cannot diverge.
    Public source trees and observation histories are fetched from /api/site only.
    """
    return compact_state(snapshot(store, batch_id, compact=True))


def _attach_compact_front(store, state):
    """Project the exact displayed observation's front state and asset states.

    Do not load the raw page/observation tree or older analyses merely to
    produce the list badge. Missing current analysis is still not_analyzed.
    """
    from .front_analysis import FRONT_ANALYZER_VERSION
    from .storage import site_key
    ids = json.dumps(sorted({site["observation_id"] for site in state["sites"]
                            if site.get("observation_id") is not None}))
    selected = {row["observation_id"]: row for row in store.rows("""
        SELECT o.id observation_id,t.url,o.observed_at,a.id analysis_id,a.analyzed_at,
               json_extract(a.result_json,'$.triage.state') triage_state,
               json_type(a.result_json) result_type
        FROM json_each(?) j JOIN observations o ON o.id=j.value
        JOIN tasks t ON t.id=o.task_id AND t.kind='client'
        LEFT JOIN front_analyses a ON a.observation_id=o.id AND a.analyzer_version=?
    """, (ids, FRONT_ANALYZER_VERSION))}
    assets = defaultdict(list)
    for row in store.rows("""
        SELECT a.observation_id,json_extract(a.result_json,'$.triage.state') triage_state
        FROM json_each(?) j JOIN front_assets a ON a.observation_id=j.value
        JOIN tasks t ON t.id=a.asset_task_id
    """, (ids,)):
        assets[row["observation_id"]].append(row["triage_state"] or "unknown")
    for site in state["sites"]:
        row = selected.get(site.get("observation_id"))
        if row is None or site_key(row["url"]) != site["site"]:
            site["front"] = {"observation_id": None, "observed_at": None, "analyzed_at": None,
                             "triage": {"state": "not_analyzed"}}
            continue
        if row["analysis_id"] is None or row["result_type"] in (None, "null"):
            triage = "not_analyzed"
        else:
            states = [row["triage_state"] or "unknown", *assets[row["observation_id"]]]
            triage = "needs_review" if "needs_review" in states else "unknown" if "unknown" in states else "no_signal"
        site["front"] = {"observation_id": row["observation_id"], "observed_at": row["observed_at"],
                         "analyzed_at": row["analyzed_at"], "triage": {"state": triage}}
    return state


def _attach_compact_paths(store, state):
    """Read the same latest explicit checks as attach_paths, without raw HTML.

    A task shared by several sites retains the same attribution as
    paths._selection: first non-excluded edge, or first edge if all excluded.
    Only the compact state is projected; details use the original report.
    """
    from .front_analysis import FRONT_ANALYZER_VERSION
    from .paths import VERSION as PATH_VERSION, _batch as path_batch, _excluded_path_site_ids
    latest = {}
    for row in store.rows("SELECT id,config_json FROM batches WHERE source='path_check' ORDER BY rowid"):
        for selected in json.loads(row["config_json"]).get("refresh_selections", []):
            latest[selected["site_id"]] = row["id"]
    sites_by_batch = defaultdict(list)
    for site in state["sites"]:
        batch_id = latest.get(site["site_id"])
        if batch_id:
            sites_by_batch[batch_id].append(site)
    for batch_id, sites in sites_by_batch.items():
        batch = path_batch(store, batch_id)
        config = batch["config"]
        excluded = _excluded_path_site_ids(config)
        selections = {row["site_id"] for row in config["refresh_selections"]}
        edges = defaultdict(list)
        for row in store.rows("""
            SELECT e.task_id,json_extract(e.evidence_json,'$.site_id') site_id
            FROM tasks t JOIN task_edges e ON e.task_id=t.id
            WHERE t.batch_id=? ORDER BY e.id
        """, (batch_id,)):
            edges[row["task_id"]].append(row["site_id"])
        states = defaultdict(set)
        for row in store.rows("""
            SELECT t.id task_id,CASE WHEN f.id IS NOT NULL
                THEN json_extract(f.result_json,'$.triage.state')
                ELSE json_extract(a.result_json,'$.front.triage.state') END triage_state
            FROM tasks t LEFT JOIN observations o ON o.task_id=t.id
            LEFT JOIN path_analyses a ON a.observation_id=o.id AND a.analyzer_version=?
            LEFT JOIN front_analyses f ON f.observation_id=o.id AND f.analyzer_version=?
            WHERE t.batch_id=? ORDER BY t.id
        """, (PATH_VERSION, FRONT_ANALYZER_VERSION, batch_id)):
            choices = edges[row["task_id"]]
            if not choices:
                raise ValueError("Attribution de parcours absente")
            site_id = next((site_id for site_id in choices if site_id not in excluded), choices[0])
            if site_id not in selections:
                raise ValueError("Attribution de parcours inconnue")
            states[site_id].add(row["triage_state"] or "unknown")
        for site in sites:
            observed_states = states[site["site_id"]]
            triage = ("needs_review" if "needs_review" in observed_states else
                      "unknown" if "unknown" in observed_states or not observed_states else "no_signal")
            site["paths"] = {"batch_id": batch_id, "state": batch["state"], "triage": {"state": triage}}
    return state


def _attach_view(store, state, compact):
    front = _attach_compact_front(store, state) if compact else attach_front(store, state)
    return attach_browser(store, front)


def compact_state(state):
    """Pure allowlisted projection consumed by the corpus table and its filters."""
    def take(value, keys):
        return {key: value[key] for key in keys if key in value} if isinstance(value, dict) else {}

    def batch(value):
        if value is None:
            return None
        result = take(value, ("id", "city", "source", "state", "created_at", "activity"))
        result["config"] = take(value.get("config"), ("activity",))
        return result

    def triage(value):
        return {"triage": take((value or {}).get("triage"), ("state",))}

    sites = []
    for site in state.get("sites", []):
        row = take(site, ("site_id", "site", "title", "observed_at", "analyzed_at", "observation_id",
                          "observation_source_batch_id", "reference_state", "human_decision",
                          "agency_ids", "agency_names", "sources", "hunt_qualified"))
        row["cms"] = take(site.get("cms"), ("name", "state"))
        row["public_state"] = take(site.get("public_state"), ("state", "coverage"))
        row["lists"] = [take(item, ("id", "name")) for item in site.get("lists", [])]
        history = site.get("wordpress_history") or {}
        row["wordpress_history"] = {**take(history, ("state", "observed_at", "current")),
                                    "observation_count": len(history.get("observations", []))}
        if "front" in site:
            row["front"] = {**take(site["front"], ("observation_id", "observed_at", "analyzed_at")),
                            **triage(site["front"])}
        if "paths" in site:
            row["paths"] = {**take(site["paths"], ("batch_id", "state")), **triage(site["paths"])}
        browser = site.get("browser")
        if "browser" in site:
            row["browser"] = ({**take(browser, ("observation_id", "observed_at", "analyzed_at")),
                               "result": triage(browser.get("result"))} if browser else None)
        if site.get("business"):
            row["business"] = {"qualification": take(site["business"].get("qualification"),
                                                     ("name", "location_state", "identity_state", "activity_state"))}
        sites.append(row)
    result = {"view": "compact", "batch": batch(state.get("batch")),
              "batches": [batch(item) for item in state.get("batches", [])], "sites": sites,
              "lists": [take(item, ("id", "name", "site_count")) for item in state.get("lists", [])],
              "refreshes": [take(item, ("id", "state", "source", "created_at", "site_count", "global_site_count"))
                            for item in state.get("refreshes", [])]}
    for key in ("revision", "api_global", "hunt"):
        if key in state:
            result[key] = state[key]
    if "agencies" in state:
        result["agencies"] = [take(item, ("id", "name", "site")) for item in state["agencies"]]
    return result


def _snapshot(store, batch_id=None, *, compact=False):
    """Lire le corpus sans déclencher de collecte, d'analyse ou de décision."""
    if batch_id is None or batch_id == "all":
        from .corpus import corpus_snapshot
        result = corpus_snapshot(store, compact=compact)
        if not result["batches"]:
            result["batch"] = None
        return _attach_view(store, result, compact)
    batches, batch = _batch_context(store, batch_id)
    all_lists = lists(store)
    if batch is None:
        return _attach_view(store, {"batch": None, "batches": [], "sites": [], "lists": all_lists, "refreshes": []}, compact)
    if batch["source"] in {"refresh", "front_check", "browser", "path_check"}:
        raise ValueError("Sélectionner le lot de découverte parent pour revoir le corpus")
    report = batch_report(store, batch["id"])
    observations = [{**row, "source_batch_id": batch["id"]} for row in report["qualification"]["observations"]]
    refreshes = []
    for row in store.rows("SELECT id,source,created_at,state,elapsed_seconds,config_json FROM batches WHERE source IN ('refresh','front_check','browser','path_check') ORDER BY rowid DESC"):
        config = json.loads(row.pop("config_json"))
        global_scope = config.get("selection_scope") == "global_corpus"
        parent_ids = config.get("provenance_batch_ids", []) if global_scope else [config.get("provenance_batch_id", config.get("parent_batch_id"))]
        if batch["id"] not in parent_ids:
            continue
        selections = [selected for selected in config.get("refresh_selections", [])
                      if not global_scope or batch["id"] in selected.get("provenance_batch_ids", [])]
        selected_sites = {selected["site"] for selected in selections}
        if row["source"] != "browser":
            observations.extend({**item, "source_batch_id": row["id"]}
                                for item in qualification_report(store, row["id"])["observations"]
                                if not global_scope or item["site"] in selected_sites)
        row["site_count"] = len(selections)
        if global_scope:
            row["global_site_count"] = len(config.get("refresh_selections", []))
        refreshes.append(row)
    direct_sites = business_site_anchors(store, report["business"]) if report.get("business") else []
    sites = site_report(report["relations"], observations, batch["id"], direct_sites)
    from .corpus import _wordpress_history
    sites = _wordpress_history(sites)
    agencies = {item["id"]: item for item in report["agencies"]}
    for site in sites:
        review = site_review_data(store, site["site_id"])
        source = next((row for row in site["technical_observations"] if row.get("observation_id") == site.get("observation_id")), {})
        site.update(scope="corpus_with_explicit_refreshes", lists=review["lists"],
                    observation_source_batch_id=source.get("source_batch_id"),
                    notes_count=len(review["notes"]),
                    agencies=[{"id": agency, "name": agencies[agency]["name"], "site": agencies[agency]["site"]}
                              for agency in site["agency_ids"] if agency in agencies])
    return _attach_view(store, {"batch": batch, "batches": batches, "sites": sites, "lists": all_lists,
            "refreshes": refreshes, "api_global": report["summary"]["api_global"],
            "business": report.get("business")}, compact)


def site_detail(store, batch_id, site_id):
    if batch_id is None or batch_id == "all":
        from .corpus import corpus_site_detail
        detail = corpus_site_detail(store, site_id)
        attach_front(store, {"sites": [detail["site"]]})
        attach_browser(store, {"sites": [detail["site"]]})
        from .paths import attach_paths
        attach_paths(store, {"sites": [detail["site"]]})
        return detail
    state = snapshot(store, batch_id)
    site = next((row for row in state["sites"] if row["site_id"] == site_id), None)
    if not site:
        raise ValueError("Site absent du lot sélectionné")
    review = site_review_data(store, site_id)
    report = batch_report(store, state["batch"]["id"])
    relations = []
    for row in report["relations"]:
        if row["id"] not in site["relation_ids"]:
            continue
        agency = store.one("SELECT o.name,s.identity_key AS site FROM organizations o JOIN sites s ON s.id=o.site_id WHERE o.id=?", (row["agency_id"],))
        relations.append({**row, "agency_name": agency["name"], "agency_site": agency["site"]})
    return {"site": site, "relations": relations, "business": site.get("business"), "lists": review["lists"],
            "notes": review["notes"], "technical_observations": site["technical_observations"]}


def collection_parent(store, batch_id, site_ids):
    """Validate a global selection without pretending it has one real parent."""
    if batch_id not in {None, "all"}:
        return batch_id
    if not isinstance(site_ids, list) or not 1 <= len(site_ids) <= 10 or any(type(item) is not int for item in site_ids):
        raise ValueError("Sélectionner de 1 à 10 identifiants de sites")
    state = snapshot(store, "all")
    for site_id in site_ids:
        site = next((row for row in state["sites"] if row["site_id"] == site_id), None)
        if site is None:
            raise ValueError("Site absent du corpus")
    return "all"


def sites_csv(state):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["lot_reference", "lot_observation", "observation_id", "site_id", "site", "etat_reference", "decision_humaine", "listes", "cms", "cms_etat",
                     "etat_public", "couverture", "url_observee", "date_observation", "sources",
                     "canal", "entreprise_observee", "identite_etat", "activite_etat", "implantation_etat",
                     "triage_facade", "signaux_facade", "lots_provenance", "wordpress_historique", "date_wordpress_historique",
                     "triage_navigateur", "date_navigateur", "observation_navigateur", "signaux_navigateur",
                     "triage_liens_internes", "lot_liens_internes", "url_en_alerte"])
    for site in state["sites"]:
        writer.writerow([safe_cell(value) for value in [
            state["batch"]["id"], site.get("observation_source_batch_id"), site.get("observation_id"),
            site["site_id"], site["site"], site["reference_state"], site["human_decision"],
            "; ".join(row["name"] for row in site["lists"]), site["cms"].get("name"), site["cms"]["state"],
            site["public_state"]["state"], site["public_state"].get("coverage"), site.get("observed_url"),
            site.get("observed_at"), "; ".join(site["sources"]),
            site.get("discovery_channel", "agency_references"),
            site.get("business", {}).get("qualification", {}).get("name"),
            site.get("business", {}).get("qualification", {}).get("identity_state"),
            site.get("business", {}).get("qualification", {}).get("activity_state"),
            site.get("business", {}).get("qualification", {}).get("location_state"),
            site.get("front", {}).get("triage", {}).get("state", "not_analyzed"),
            "; ".join(finding["code"] for finding in site.get("front", {}).get("findings", [])),
            "; ".join(site.get("provenance_batch_ids", [state["batch"]["id"]])),
            site.get("wordpress_history", {}).get("state"),
            site.get("wordpress_history", {}).get("observed_at"),
            ((site.get("browser") or {}).get("result") or {}).get("triage", {}).get("state", "not_observed"),
            (site.get("browser") or {}).get("observed_at"),
            (site.get("browser") or {}).get("observation_id"),
            "; ".join(finding["code"] for finding in ((site.get("browser") or {}).get("result") or {}).get("findings", [])),
            site.get("paths", {}).get("triage", {}).get("state", "not_observed"),
            site.get("paths", {}).get("batch_id"),
            "; ".join(page["url"] for page in site.get("paths", {}).get("pages", []) if page["triage"]["state"] == "needs_review"),
        ]])
    return "\ufeff" + stream.getvalue()
