"""Réévaluer une extraction depuis le cache, avec historique et sans réseau.

Les preuves d'origine et décisions humaines sont conservées. Une correction de
parseur ajoute une analyse et des appréciations automatiques ; elle n'écrit aucun
rejet humain et ne remplace pas la date de l'observation publique.
"""
import json

from .collection import normalize_url
from .pipeline import _queue_links
from .references import EXTRACTOR_VERSION, extract_page
from .storage import dumps, now


def reextract_batch(store, batch_id):
    batch = store.batch(batch_id)
    if batch["source"] == "business":
        from .business import reextract_business
        return reextract_business(store, batch_id)
    updated = 0
    expectations = {}
    queued = []
    with store.transaction():
        for observation in store.rows("SELECT o.*,t.agency_id,t.kind,t.url,t.depth,t.batch_id,t.id AS task_number FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch_id,)):
            page = json.loads(observation["page_json"])
            if "text" not in page or page.get("error") or page.get("status") != 200 or page.get("external_redirect") or page.get("compressed"):
                continue
            if store.one("SELECT id FROM extraction_history WHERE observation_id=? AND extractor_version=?", (observation["id"], EXTRACTOR_VERSION)):
                continue
            old = json.loads(observation["extraction_json"])
            if old.get("extractor_version") == EXTRACTOR_VERSION:
                # A freshly collected page already uses this extractor; it need
                # not acquire two history rows with the same unique version.
                continue
            store.db.execute("INSERT OR IGNORE INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json) VALUES (?,?,?,?)",
                             (observation["id"], old.get("extractor_version", "legacy"), now(), dumps(old)))
            role = observation["kind"] if observation["kind"] in {"agency", "portfolio", "project", "client"} else "agency"
            extraction = extract_page(page["final_url"], page["text"], city=batch["city"], role=role,
                                      cities=batch["config"].get("cities"))
            data = {k: v for k, v in extraction.items() if k != "text"}
            cursor = store.db.execute("INSERT INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json) VALUES (?,?,?,?)", (observation["id"], EXTRACTOR_VERSION, now(), dumps(data)))
            analysis_id = cursor.lastrowid
            old_claims = store.rows("SELECT * FROM claims WHERE observation_id=?", (observation["id"],))
            new_refs = extraction.get("references", []) if role != "client" else []
            new_keys = {(ref.get("url"), ref.get("href"), ref.get("locator")) for ref in new_refs}
            for claim in old_claims:
                ref = json.loads(claim["data_json"])
                matched = (ref.get("url"), ref.get("href"), ref.get("locator")) in new_keys
                store.db.execute("INSERT OR IGNORE INTO claim_assessments(claim_id,analysis_id,state,reason,assessed_at) VALUES (?,?,?,?,?)",
                                 (claim["id"], analysis_id, "superseded" if matched else "excluded",
                                  "Nouvelle extraction conservée" if matched else "La nouvelle extraction ne relève pas de référence client à cet emplacement", now()))
            task = {"id": observation["task_number"], "batch_id": batch_id, "agency_id": observation["agency_id"],
                    "url": observation["url"], "kind": observation["kind"], "depth": observation["depth"]}
            partial = bool(page.get("truncated") or extraction.get("coverage", {}).get("limits_reached"))
            allowed = set()
            for ref in new_refs:
                ref = {**ref, "source_url": page["final_url"], "source_observed_at": page.get("fetched_at"),
                       "partial_source": partial, "extractor_version": EXTRACTOR_VERSION}
                store.claim(observation["agency_id"], observation["id"], ref)
                if ref.get("url") and ref.get("state") == "candidate" and not partial:
                    try:
                        allowed.add(normalize_url(ref.get("fetch_url") or ref["url"]))
                        queued.append((task, normalize_url(ref.get("fetch_url") or ref["url"]), ref))
                    except (ValueError, UnicodeError):
                        continue
            if not partial and role != "client":
                for link in extraction.get("internal_links", []):
                    try:
                        allowed.add(normalize_url(link.get("fetch_url") or link["url"]))
                    except (ValueError, UnicodeError):
                        pass
            expectations[observation["task_number"]] = allowed
            store.db.execute("UPDATE observations SET extraction_json=? WHERE id=?", (dumps(data), observation["id"]))
            updated += 1
        # Annuler seulement les visites encore en attente dont toutes les sources
        # réévaluées ont perdu l'attribution. Les visites et preuves déjà faites restent.
        for task in store.rows("SELECT * FROM tasks WHERE batch_id=? AND state IN ('pending','running') AND kind!='agency'", (batch_id,)):
            edges = store.rows("SELECT parent_task_id FROM task_edges WHERE task_id=?", (task["id"],))
            if edges and all(edge["parent_task_id"] in expectations and task["url"] not in expectations[edge["parent_task_id"]] for edge in edges):
                store.db.execute("UPDATE tasks SET state='skipped',error='Lien non retenu après réanalyse automatique',updated_at=? WHERE id=?", (now(), task["id"]))
        for observation in store.rows("SELECT o.id AS observation_id,o.extraction_json,t.* FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.state='done'", (batch_id,)):
            task = dict(observation)
            extraction = json.loads(observation["extraction_json"])
            if task["kind"] != "client" and not extraction.get("coverage", {}).get("limits_reached"):
                _queue_links(store, task, extraction, observation["observation_id"])
        for task, url, ref in queued:
            count = store.db.execute("SELECT COUNT(*) FROM tasks WHERE batch_id=? AND agency_id=? AND kind='client' AND state!='skipped'", (batch_id, task["agency_id"])).fetchone()[0]
            if count < batch["config"].get("max_clients_per_agency", batch["config"]["max_projects_per_agency"]):
                store.enqueue(batch_id, task["agency_id"], url, "client", priority=1,
                              parent_task_id=task["id"], evidence={**ref, "reanalysis": EXTRACTOR_VERSION})
        if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)):
            store.db.execute("UPDATE batches SET state='paused' WHERE id=? AND state='complete'", (batch_id,))
    return {"observations_reanalyzed": updated, "extractor_version": EXTRACTOR_VERSION, "network_calls": 0}
