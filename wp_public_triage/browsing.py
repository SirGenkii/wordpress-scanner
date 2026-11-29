"""Explicit browser observations, separate from HTML/CMS and human decisions.

The renderer is optional. Reading these reports never imports Playwright, starts
a browser, performs analysis or makes a request. All network attempts belong to
the same persistent GET ledger as ordinary collection.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import time

from .pipeline import RequestReservation
from .refresh import REFUSAL_HOURS, _date, _recent_refusal, create_refresh
from .storage import BudgetExceeded, dumps, now, site_key


BROWSER_LIMITS = {"max_sites": 5, "max_gets": 300, "max_seconds": 600,
                  "task_seconds": 60, "max_requests_per_site": 80,
                  "max_bytes_per_site": 12 * 1024 * 1024}


def create_browser_check(store, parent_batch_id, site_ids):
    if not isinstance(site_ids, (list, tuple)) or not 1 <= len(site_ids) <= BROWSER_LIMITS["max_sites"]:
        raise ValueError("Sélectionner de 1 à 5 sites pour le rendu navigateur")
    parent = store.batch(parent_batch_id) if parent_batch_id != "all" else None
    if parent and parent["source"] == "browser":
        if not set(site_ids) <= {row["site_id"] for row in parent["config"]["refresh_selections"]}:
            raise ValueError("Site absent du lot navigateur parent")
        if parent["config"].get("selection_scope") != "global_corpus":
            parent_batch_id = parent["config"]["provenance_batch_id"]
    with store.transaction():
        batch_id = create_refresh(store, parent_batch_id, site_ids)
        config = {**store.batch(batch_id)["config"], **BROWSER_LIMITS,
                  "purpose": "passive_browser_render", "raw_retention_days": 30}
        store.db.execute("UPDATE batches SET source='browser',config_json=? WHERE id=?", (dumps(config), batch_id))
        store.db.execute("UPDATE tasks SET kind='browser' WHERE batch_id=?", (batch_id,))
    return batch_id


def _batch(store, batch_id):
    batch = store.batch(batch_id)
    if batch["source"] != "browser":
        raise ValueError("Ce lot n'est pas un rendu navigateur")
    for key, maximum in BROWSER_LIMITS.items():
        value = batch["config"].get(key)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Limite navigateur invalide : " + key)
    return batch


def artifact_root(store):
    return store.path.resolve().parent / "browser"


def screenshot_path(store, observation_id):
    if type(observation_id) is not int or not 1 <= observation_id <= 2 ** 63 - 1:
        raise ValueError("Observation navigateur invalide")
    row = store.one("SELECT capture_json,artifacts_expires_at FROM browser_observations WHERE id=?", (observation_id,))
    if not row:
        raise ValueError("Observation navigateur absente")
    try:
        expires = datetime.fromisoformat(row["artifacts_expires_at"])
    except (ValueError, TypeError):
        raise ValueError("Date de conservation invalide") from None
    if not expires.tzinfo or expires <= datetime.now(timezone.utc):
        raise ValueError("Capture expirée")
    shot = json.loads(row["capture_json"]).get("screenshot") or {}
    path = Path(shot.get("path") or "").resolve()
    root = artifact_root(store).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Capture indisponible")
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(data).hexdigest() != shot.get("sha256"):
        raise ValueError("Capture invalide")
    return path


def purge_browser_artifacts(store):
    """Remove expired local PNGs while keeping their hash, facts and analyses."""
    removed = 0
    for row in store.rows("SELECT id,capture_json FROM browser_observations WHERE artifacts_expires_at<=?", (now(),)):
        capture = json.loads(row["capture_json"])
        shot = capture.get("screenshot") or {}
        if not shot.get("path"):
            continue
        path = Path(shot["path"]).resolve()
        if path.is_relative_to(artifact_root(store).resolve()) and path.is_file():
            path.unlink()
            removed += 1
        capture["screenshot"] = {key: value for key, value in shot.items() if key != "path"}
        capture["artifacts_expired"] = True
        with store.transaction():
            store.db.execute("UPDATE browser_observations SET capture_json=? WHERE id=?", (dumps(capture), row["id"]))
    return removed


def analyze_browser_batch(store, batch_id=None):
    from .browser_analysis import BROWSER_ANALYZER_VERSION, analyze_browser
    if batch_id is not None:
        _batch(store, batch_id)
    query = "SELECT o.* FROM browser_observations o JOIN tasks t ON t.id=o.task_id"
    created = reused = 0
    for row in store.rows(query + (" WHERE t.batch_id=?" if batch_id is not None else "") + " ORDER BY o.id", (batch_id,) if batch_id is not None else ()):
        if store.one("SELECT id FROM browser_analyses WHERE observation_id=? AND analyzer_version=?", (row["id"], BROWSER_ANALYZER_VERSION)):
            reused += 1
            continue
        result = analyze_browser(json.loads(row["capture_json"]))
        with store.transaction():
            cursor = store.db.execute("INSERT OR IGNORE INTO browser_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                     (row["id"], BROWSER_ANALYZER_VERSION, now(), dumps(result)))
            created += cursor.rowcount
    return {"analyses_created": created, "analyses_reused": reused, "network_calls": 0}


def browser_report(store, batch_id=None):
    from .browser_analysis import BROWSER_ANALYZER_VERSION
    if batch_id is not None:
        _batch(store, batch_id)
    rows = store.rows("""SELECT t.id AS task_id,t.batch_id,t.url,t.state AS task_state,
                             o.id AS observation_id,o.observed_at,o.recorded_at,o.renderer_version,
                             o.capture_json,o.artifacts_expires_at
                      FROM tasks t LEFT JOIN browser_observations o ON o.task_id=t.id
                      WHERE t.kind='browser'""" + (" AND t.batch_id=?" if batch_id is not None else "") + " ORDER BY t.id", (batch_id,) if batch_id is not None else ())
    states = Counter()
    for row in rows:
        row["site"] = site_key(row["url"])
        row["capture"] = json.loads(row.pop("capture_json")) if row["capture_json"] else None
        row.update(result=None, analyzed_at=None, history=[])
        if row["observation_id"] is not None:
            for analysis in store.rows("SELECT * FROM browser_analyses WHERE observation_id=? ORDER BY id", (row["observation_id"],)):
                analysis["result"] = json.loads(analysis.pop("result_json"))
                row["history"].append(analysis)
                if analysis["analyzer_version"] == BROWSER_ANALYZER_VERSION:
                    row.update(result=analysis["result"], analyzed_at=analysis["analyzed_at"])
            if ((row["capture"] or {}).get("screenshot") or {}).get("path") and row["artifacts_expires_at"] > now():
                row["screenshot_url"] = "/api/browser/screenshot?id=" + str(row["observation_id"])
        states[(row["result"] or {}).get("triage", {}).get("state", "not_observed")] += 1
    pending = sum(row["task_state"] in {"pending", "running"} for row in rows)
    return {"observations": rows, "summary": {"tasks": len(rows), "observations": sum(row["observation_id"] is not None for row in rows),
             "triage_states": dict(states)}, "pending_tasks": pending, "resume_required": bool(pending)}


def attach_browser(store, state, batch_id=None):
    from .site_reporting import _observed_order
    report = browser_report(store, batch_id)
    counts = Counter()
    for site in state.get("sites", []):
        rows = [row for row in report["observations"] if row["site"] == site["site"] and row["observation_id"] is not None]
        rows.sort(key=_observed_order)
        latest = rows[-1] if rows else None
        site.update(browser=latest, browser_observations=rows)
        counts[((latest or {}).get("result") or {}).get("triage", {}).get("state", "not_observed")] += 1
    state["browser"] = {**report["summary"], "visible_triage_states": dict(counts)}
    return state


def _record(store, task, capture):
    # Binary responses and raw screenshot bytes never enter the database.
    capture = {key: value for key, value in capture.items() if key not in {"body_b64", "screenshot_b64", "raw_html"}}
    shot = capture.get("screenshot")
    if shot:
        path = Path(shot.get("path") or "").resolve()
        if not path.is_relative_to(artifact_root(store).resolve()):
            capture["screenshot"] = None
            capture["limitations"] = list(capture.get("limitations", [])) + ["Capture hors du dossier autorisé ignorée"]
    expiry = capture.pop("_source_artifacts_expires_at", None) or (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    with store.transaction():
        store.db.execute("INSERT OR IGNORE INTO browser_observations(task_id,observed_at,recorded_at,renderer_version,capture_json,artifacts_expires_at) VALUES (?,?,?,?,?,?)",
                         (task["id"], capture.get("observed_at"), now(), capture.get("renderer_version", "unknown"), dumps(capture), expiry))
        state = "done" if capture.get("state") == "observed" else "partial" if capture.get("state") == "partial" else "blocked"
        store.db.execute("UPDATE tasks SET state=?,error=?,updated_at=? WHERE id=?", (state, str(capture.get("error") or "")[:250] or None, now(), task["id"]))


def _browser_refusal(store, url):
    records = []
    for row in store.rows("""SELECT o.id,o.observed_at,o.capture_json,o.artifacts_expires_at FROM browser_observations o
                             JOIN tasks t ON t.id=o.task_id WHERE t.url=?""", (url,)):
        capture = json.loads(row["capture_json"])
        date = _date(row["observed_at"])
        fallback = datetime.max if capture.get("state") == "blocked" else datetime.min
        records.append((date or fallback.replace(tzinfo=timezone.utc), row, capture))
    for _, row, capture in sorted(records, key=lambda item: (item[0], item[1]["id"]), reverse=True):
        if capture.get("state") != "blocked":
            if any(resource.get("resource_type") == "document" and resource.get("decision") == "fetched"
                   and resource.get("status") == 200 and not resource.get("error")
                   for resource in capture.get("resources", [])):
                return None
            continue
        date = _date(row["observed_at"])
        if date is not None and date < datetime.now(timezone.utc) - timedelta(hours=REFUSAL_HOURS):
            return None
        # A newer successful HTML GET also establishes that access recovered.
        for observation in store.rows("SELECT o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.url=?", (url,)):
            page = json.loads(observation["page_json"])
            fetched = _date(page.get("fetched_at"))
            if (date is not None and fetched is not None and fetched > date and page.get("status") == 200
                    and page.get("profile") == "direct" and not page.get("error")
                    and not page.get("external_redirect") and not page.get("challenge")):
                return None
        return {**capture, "origin_browser_observation_id": row["id"],
                "_source_artifacts_expires_at": row["artifacts_expires_at"],
                "limitations": list(capture.get("limitations", [])) + ["Refus navigateur récent conservé 48 heures ; aucune nouvelle requête"]}
    return None


def run_browser_check(store, batch_id, renderer=None, progress=print, stop_after=None):
    _batch(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    if renderer is None:
        from .browser_runtime import render_page
        renderer = render_page
    store.recover(batch_id)
    batch = _batch(store, batch_id)
    config, started = batch["config"], time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    state, reason, processed = "complete", None, 0
    try:
        with store.transaction():
            store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (time.time(), batch_id))
        while True:
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND kind='browser' AND state='pending' ORDER BY id LIMIT 1", (batch_id,))
            if not task:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BudgetExceeded("Durée du lot navigateur atteinte")
            used = store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            refusal = _recent_refusal(store, task["url"])
            browser_refusal = _browser_refusal(store, task["url"])
            if refusal is None and browser_refusal is None and used >= config["max_gets"]:
                raise BudgetExceeded("Budget GET du lot navigateur atteint")
            if task["attempts"] >= 2:
                capture = {"state": "error", "requested_url": task["url"], "observed_at": None, "error": "Plafond de tentatives atteint", "limitations": ["Aucun nouveau rendu effectué"]}
            elif refusal is not None:
                capture = {"state": "blocked", "requested_url": task["url"], "observed_at": refusal.get("fetched_at"),
                           "origin_observation_id": refusal.get("reused_observation_id"), "error": refusal.get("refresh_deferred"),
                           "limitations": ["Refus récent conservé ; aucun rendu ni contournement"]}
            elif browser_refusal is not None:
                capture = browser_refusal
            else:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
                progress("[%s] navigateur %s" % (batch_id, task["url"]))
                capture = renderer(task["url"], seconds=min(config["task_seconds"], remaining),
                                   max_requests=min(config["max_requests_per_site"], config["max_gets"] - used),
                                   max_bytes=config["max_bytes_per_site"],
                                   before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]),
                                   artifact_dir=artifact_root(store) / batch_id / str(task["id"]))
            if capture.get("state") == "unavailable":
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='pending',attempts=MAX(0,attempts-1),error=?,updated_at=? WHERE id=?",
                                     (str(capture.get("error") or "Rendu indisponible")[:250], now(), task["id"]))
                state, reason = "paused", capture.get("error") or "Rendu indisponible"
                break
            _record(store, task, capture)
            analyze_browser_batch(store, batch_id)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
                break
    except BudgetExceeded as error:
        state, reason = "limited", str(error)
        progress(reason)
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    return {**store.summary(batch_id), "browser": browser_report(store, batch_id), "limit_reason": reason}
