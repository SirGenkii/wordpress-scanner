"""Qualification passive et reprenable des observations clients déjà conservées.

Aucun appel réseau ou fournisseur : une analyse est attachée à une observation,
pas à l'offre WordPress de son agence. Chaque version ajoute un résultat immuable ;
l'expiration du HTML ne supprime pas les analyses ni les décisions antérieures.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json

from .storage import dumps, now, site_key
from .technology import ANALYZER_VERSION, analyze_observation


def _client_rows(store, batch_id):
    # Vérifier le lot, y compris lorsqu'il ne contient encore aucune observation.
    store.batch(batch_id)
    return store.rows("""
        SELECT t.id AS task_id,t.agency_id,t.url,t.state AS task_state,
               o.id AS observation_id,o.observed_at,o.raw_expires_at,
               json_extract(o.page_json,'$.sha256') AS observation_sha256
        FROM tasks t LEFT JOIN observations o ON o.task_id=t.id
        WHERE t.batch_id=? AND t.kind='client' ORDER BY t.id
    """, (batch_id,))


def _page_for_analysis(row):
    page = json.loads(row["page_json"])
    page.setdefault("requested_url", row["url"])
    page.setdefault("final_url", row["url"])
    page.setdefault("fetched_at", row["observed_at"])
    # Une connexion ouverte depuis longtemps peut franchir l'échéance après le
    # nettoyage effectué à l'ouverture du Store. Ne pas réutiliser ce brut expiré.
    try:
        expires = datetime.fromisoformat(row["raw_expires_at"])
        expired = expires.tzinfo is None or expires <= datetime.now(timezone.utc)
    except (ValueError, TypeError):
        expired = True
    if expired:
        page.pop("text", None)
        page["raw_expired"] = True
    return page


def _stored_page_for_analysis(store, row):
    """Load one observation body only after its missing analysis is established."""
    raw = store.one("SELECT page_json FROM observations WHERE id=?", (row["observation_id"],))
    if raw is None:
        raise ValueError("Observation conservée introuvable")
    return _page_for_analysis({**row, "page_json": raw["page_json"]})


def qualification_report(store, batch_id):
    """Lire les résultats, leur histoire et les manques sans analyse implicite.

    Une tâche sans observation reste présente avec result=None et observation_id
    nul. Une observation non analysée n'est jamais présentée comme non-WordPress.
    L'agrégation d'identités et les choix de revue restent des vues séparées.
    """
    rows = _client_rows(store, batch_id)
    report = []
    cms, public, coverage = Counter(), Counter(), Counter()
    missing, unobserved = 0, 0
    for row in rows:
        entry = {key: row[key] for key in ("task_id", "agency_id", "url", "task_state", "observation_id", "observed_at")}
        entry.update(site=site_key(row["url"]), analysis_id=None, analyzed_at=None,
                     result=None, history=[], observation_sha256=None)
        if row["observation_id"] is None:
            unobserved += 1
        else:
            entry["observation_sha256"] = row["observation_sha256"]
            for analysis in store.rows("SELECT * FROM technical_analyses WHERE observation_id=? ORDER BY id", (row["observation_id"],)):
                analysis["result"] = json.loads(analysis.pop("result_json"))
                entry["history"].append(analysis)
                if analysis["analyzer_version"] == ANALYZER_VERSION:
                    entry.update(analysis_id=analysis["id"], analyzed_at=analysis["analyzed_at"],
                                 result=analysis["result"])
            if entry["result"] is None:
                missing += 1
            else:
                result = entry["result"]
                cms[result.get("cms", {}).get("state", "unknown")] += 1
                public[result.get("public_state", {}).get("state", "unknown")] += 1
                coverage[result.get("public_state", {}).get("coverage", "unknown")] += 1
        report.append(entry)
    summary = {
        "client_tasks": len(rows), "observations": len(rows) - unobserved,
        "analyses": len(rows) - unobserved - missing,
        "missing_analyses": missing, "not_observed": unobserved,
        "cms_states": dict(cms), "public_states": dict(public),
        "coverage_states": dict(coverage),
    }
    return {"analyzer_version": ANALYZER_VERSION, "summary": summary, "observations": report}


def qualify_batch(store, batch_id, stop_after=None):
    """Analyser chaque observation client manquante, avec checkpoint par résultat.

    Relancer la commande réutilise les analyses existantes pour cette version.
    stop_after borne les nouvelles analyses pour les recettes de reprise locales.
    Aucun compteur de collecte, qualification humaine ou preuve n'est modifié.
    """
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    created = reused = 0
    for row in _client_rows(store, batch_id):
        if row["observation_id"] is None:
            continue
        existing = store.one("SELECT id FROM technical_analyses WHERE observation_id=? AND analyzer_version=?",
                             (row["observation_id"], ANALYZER_VERSION))
        if existing:
            reused += 1
            continue
        result = analyze_observation(_stored_page_for_analysis(store, row))
        if result.get("analyzer_version") != ANALYZER_VERSION:
            raise ValueError("Version du résultat incompatible avec l'analyseur")
        with store.transaction():
            cursor = store.db.execute("INSERT OR IGNORE INTO technical_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                      (row["observation_id"], ANALYZER_VERSION, now(), dumps(result)))
            created += cursor.rowcount
        if stop_after is not None and created >= stop_after:
            break
    summary = qualification_report(store, batch_id)["summary"]
    return {"analyzer_version": ANALYZER_VERSION, **summary, "analyses_created": created,
            "analyses_reused": reused, "network_calls": 0}
