"""Passive front triage, cached analyses and explicit bounded resource checks.

Reading a report never collects or analyses anything. A front_check is a separate
explicit refresh of known client URLs, followed by up to two declared local asset
GETs. HTML and resource observations keep their original dates and provenance.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import re
import time
from urllib.parse import urlsplit

from .collection import CSS_ACCEPT, SCRIPT_ACCEPT, collect_page
from .front_analysis import FRONT_ANALYZER_VERSION, analyze_front, critical_assets
from .pipeline import RequestReservation
from .qualification import _page_for_analysis, _stored_page_for_analysis
from .refresh import REFRESH_LIMITS, REFUSAL_HOURS, _date, _is_refusal, _refresh_batch, create_refresh, run_refresh
from .site_reporting import _observed_order
from .storage import BudgetExceeded, dumps, now, site_key
from .technology import analyze_observation


ASSET_ANALYZER_VERSION = "front-assets-1"
_ASSET_FACT_KEYS = {"requested_url", "final_url", "profile", "fetched_at", "status", "content_type", "sha256",
                    "error", "external_redirect", "truncated", "compressed", "redirects", "requests",
                    "deadline_exceeded", "reused_asset_id", "refresh_deferred", "not_observed", "request_accept"}
_JS_MIMES = {"text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript",
             "application/x-javascript", "text/jscript"}


def _client_rows(store, batch_id=None):
    if batch_id is not None:
        store.batch(batch_id)
    return store.rows("""SELECT t.id AS task_id,t.batch_id,t.agency_id,t.url,t.state AS task_state,
                                 o.id AS observation_id,o.observed_at,o.raw_expires_at,
                                 json_extract(o.page_json,'$.sha256') AS observation_sha256
                          FROM tasks t LEFT JOIN observations o ON o.task_id=t.id
                          WHERE t.kind='client'""" + (" AND t.batch_id=?" if batch_id is not None else "") + " ORDER BY t.id",
                      (batch_id,) if batch_id is not None else ())


def _asset_result(asset, page):
    """Interpret only HTTP/MIME facts; never parse or execute the CSS/JS body."""
    status = page.get("status")
    result = {"analyzer_version": ASSET_ANALYZER_VERSION, "source_url": asset["source_url"],
              "asset_url": asset["url"], "kind": asset["kind"], "observed_at": page.get("fetched_at"),
              "public_state": {"state": "unknown", "status": status, "reason": "Ressource non observée"},
              "triage": {"state": "unknown", "reasons": []}, "findings": [],
              "limitations": ["Ressource déclarée par le HTML ; sa nécessité réelle pour le rendu n'est pas établie.",
                              "GET public seulement ; ni exécution JavaScript, ni rendu CSS, ni test de sécurité.",
                              "Une anomalie de ressource ne détermine ni son impact visuel ni sa cause."]}

    def unknown(reason, state="unknown"):
        result["public_state"].update(state=state, reason=reason)
        result["triage"]["reasons"] = [reason]
        return result

    if page.get("external_redirect"):
        return unknown("Destination externe non suivie")
    if _is_refusal(page):
        return unknown("Accès refusé ou limité ; ressource non observée", "blocked")
    if page.get("error") or page.get("not_observed"):
        return unknown(str(page.get("error") or "Aucune collecte effectuée")[:250])
    if page.get("truncated") or page.get("compressed"):
        return unknown("Réponse partielle ou compressée non interprétée", "partial")

    def finding(code, summary, kind, locator, value):
        result["findings"].append({"code": code, "category": "availability", "severity": "warning",
                                   "summary": summary, "confidence": "observed",
                                   "evidence": [{"kind": kind, "locator": locator, "value": str(value)[:400]}]})
        result["triage"].update(state="needs_review", reasons=[code])

    if isinstance(status, int) and (status in {404, 410} or 500 <= status <= 599):
        result["public_state"].update(state="http_error", reason=f"Réponse HTTP {status} observée")
        finding("asset_http_error", "Une ressource déclarée répond en erreur ; impact sur le rendu et cause non établis.",
                "http_status", "response/status", status)
        return result
    if status != 200:
        return unknown("Aucune ressource HTTP 200 exploitable")
    content_type = (page.get("content_type") or "").lower().split(";", 1)[0].strip()
    is_html = content_type in {"text/html", "application/xhtml+xml"}
    if is_html and analyze_observation(page)["public_state"]["state"] == "blocked":
        return unknown("Challenge anti-robot ; ressource non observée", "blocked")
    if is_html:
        result["public_state"].update(state="observable", reason="Type HTML renvoyé pour une ressource CSS/JS déclarée")
        finding("asset_html_instead_of_code", "Une ressource CSS/JS déclarée renvoie du HTML ; vérifier la réponse et son impact.",
                "content_type", "response/content-type", content_type)
        return result
    allowed = {"text/css"} if asset["kind"] == "stylesheet" else _JS_MIMES
    if content_type not in allowed:
        return unknown("Type MIME absent ou inattendu ; interprétation par le navigateur non vérifiée")
    result["public_state"].update(state="observable", reason="HTTP 200 et type MIME attendu observés")
    result["triage"].update(state="no_signal", reasons=["no_supported_asset_indicator"])
    return result


def _asset_rows(store, observation_id):
    result = []
    for row in store.rows("""SELECT a.*,t.state AS task_state,t.attempts,t.error AS task_error
                             FROM front_assets a JOIN tasks t ON t.id=a.asset_task_id
                             WHERE a.observation_id=? ORDER BY a.id""", (observation_id,)):
        row["facts"] = json.loads(row.pop("facts_json")) if row["facts_json"] is not None else None
        row["result"] = json.loads(row.pop("result_json")) if row["result_json"] is not None else None
        result.append(row)
    return result


def _combine(entry):
    result = entry["result"] or {}
    findings = [{**finding, "observation_id": entry["observation_id"], "analysis_id": entry["analysis_id"],
                 "source_url": result.get("source_url") or entry["url"],
                 "observed_at": result.get("observed_at") or entry["observed_at"],
                 "analyzer_version": result.get("analyzer_version")}
                for finding in result.get("findings", [])]
    limitations = list(result.get("limitations", []))
    states = [result.get("triage", {}).get("state", "unknown")]
    reasons = list(result.get("triage", {}).get("reasons", ["not_analyzed"]))
    for asset in entry["assets"]:
        analysis = asset["result"] or {}
        states.append(analysis.get("triage", {}).get("state", "unknown"))
        reasons.extend(analysis.get("triage", {}).get("reasons", ["asset_not_observed"]))
        limitations.extend(analysis.get("limitations", []))
        findings.extend({**finding, "observation_id": entry["observation_id"], "asset_id": asset["id"],
                         "asset_task_id": asset["asset_task_id"], "asset_url": asset["url"],
                         "source_url": asset["source_url"], "observed_at": analysis.get("observed_at"),
                         "analyzer_version": analysis.get("analyzer_version")}
                        for finding in analysis.get("findings", []))
    state = "needs_review" if "needs_review" in states else "unknown" if "unknown" in states else "no_signal"
    entry.update(findings=findings, triage={"state": state, "reasons": list(dict.fromkeys(reasons))},
                 limitations=list(dict.fromkeys(limitations)) or ["Aucune analyse front disponible ; aucune collecte implicite."],
                 analyzer_version=result.get("analyzer_version"))
    return entry


def front_report(store, batch_id=None):
    """Read saved front analyses and resource facts, with no implicit work."""
    observations, states, finding_counts, asset_states = [], Counter(), Counter(), Counter()
    missing = unobserved = asset_count = asset_observed = asset_pending = 0
    for row in _client_rows(store, batch_id):
        entry = {key: row[key] for key in ("task_id", "batch_id", "agency_id", "url", "task_state", "observation_id", "observed_at")}
        entry.update(site=site_key(row["url"]), analysis_id=None, analyzed_at=None, result=None,
                     history=[], assets=[], observation_sha256=None)
        if row["observation_id"] is None:
            unobserved += 1
        else:
            entry["observation_sha256"] = row["observation_sha256"]
            for analysis in store.rows("SELECT * FROM front_analyses WHERE observation_id=? ORDER BY id", (row["observation_id"],)):
                analysis["result"] = json.loads(analysis.pop("result_json"))
                entry["history"].append(analysis)
                if analysis["analyzer_version"] == FRONT_ANALYZER_VERSION:
                    entry.update(analysis_id=analysis["id"], analyzed_at=analysis["analyzed_at"], result=analysis["result"])
            if entry["result"] is None:
                missing += 1
            entry["assets"] = _asset_rows(store, row["observation_id"])
        _combine(entry)
        states[entry["triage"]["state"]] += 1
        finding_counts.update(finding["code"] for finding in entry["findings"])
        for asset in entry["assets"]:
            asset_count += 1
            asset_observed += asset["observed_at"] is not None
            asset_pending += asset["task_state"] in {"pending", "running"}
            asset_states[(asset["result"] or {}).get("triage", {}).get("state", "unknown")] += 1
        observations.append(entry)
    pending = store.one("SELECT COUNT(*) AS n FROM tasks WHERE kind IN ('client','front_asset') AND state IN ('pending','running')" +
                        (" AND batch_id=?" if batch_id is not None else ""), (batch_id,) if batch_id is not None else ())["n"]
    report = {"analyzer_version": FRONT_ANALYZER_VERSION, "observations": observations,
              "summary": {"client_tasks": len(observations), "observations": len(observations) - unobserved,
                          "analyses": len(observations) - unobserved - missing, "missing_analyses": missing,
                          "not_observed": unobserved, "triage_states": dict(states), "findings_by_code": dict(finding_counts),
                          "assets": asset_count, "asset_observations": asset_observed, "asset_pending": asset_pending,
                          "asset_states": dict(asset_states)}, "pending_tasks": pending, "resume_required": pending > 0}
    if batch_id is not None:
        batch = store.batch(batch_id)
        if batch["source"] == "front_check":
            report.update(parent_batch_id=batch["config"]["parent_batch_id"], provenance_batch_id=batch["config"]["provenance_batch_id"],
                          limits={key: batch["config"][key] for key in REFRESH_LIMITS})
    return report


def analyze_front_batch(store, batch_id=None, stop_after=None):
    """Create missing versioned results from retained HTML only; never refresh."""
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    created = reused = 0
    for row in _client_rows(store, batch_id):
        if row["observation_id"] is None:
            continue
        if store.one("SELECT id FROM front_analyses WHERE observation_id=? AND analyzer_version=?", (row["observation_id"], FRONT_ANALYZER_VERSION)):
            reused += 1
            continue
        result = analyze_front(_stored_page_for_analysis(store, row))
        if result.get("analyzer_version") != FRONT_ANALYZER_VERSION:
            raise ValueError("Version du résultat incompatible avec l'analyseur front")
        with store.transaction():
            cursor = store.db.execute("INSERT OR IGNORE INTO front_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                      (row["observation_id"], FRONT_ANALYZER_VERSION, now(), dumps(result)))
            created += cursor.rowcount
        if stop_after is not None and created >= stop_after:
            break
    return {"analyzer_version": FRONT_ANALYZER_VERSION, **front_report(store, batch_id)["summary"],
            "analyses_created": created, "analyses_reused": reused, "network_calls": 0}


def analyze_site_page_fronts(store, batch_id=None, stop_after=None):
    """Reanalyse saved path HTML explicitly; never visit or queue another URL.

    site_page stays outside the client HTML report. Current versioned results
    live in front_analyses while each combined path_analyses row is immutable.
    """
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    if batch_id is not None:
        store.batch(batch_id)
    rows = store.rows("""SELECT t.url,o.id AS observation_id,o.observed_at,o.raw_expires_at
                         FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.kind='site_page'"""
                      + (" AND t.batch_id=?" if batch_id is not None else "") + " ORDER BY o.id",
                      (batch_id,) if batch_id is not None else ())
    created = reused = 0
    for row in rows:
        if store.one("SELECT id FROM front_analyses WHERE observation_id=? AND analyzer_version=?", (row["observation_id"], FRONT_ANALYZER_VERSION)):
            reused += 1
            continue
        result = analyze_front(_stored_page_for_analysis(store, row))
        if result.get("analyzer_version") != FRONT_ANALYZER_VERSION:
            raise ValueError("Version du résultat incompatible avec l'analyseur front")
        with store.transaction():
            cursor = store.db.execute("INSERT OR IGNORE INTO front_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                      (row["observation_id"], FRONT_ANALYZER_VERSION, now(), dumps(result)))
            created += cursor.rowcount
        if stop_after is not None and created >= stop_after:
            break
    return {"analyzer_version": FRONT_ANALYZER_VERSION, "site_page_observations": len(rows),
            "analyses_created": created, "analyses_reused": reused, "network_calls": 0}


def attach_front(store, state):
    """Attach the exact displayed observation, never borrow an older diagnosis."""
    report = front_report(store)
    by_id = {row["observation_id"]: row for row in report["observations"] if row["observation_id"] is not None}
    for site in state.get("sites", []):
        rows = sorted([row for row in report["observations"] if row["site"] == site["site"]], key=_observed_order)
        selected = by_id.get(site.get("observation_id"))
        if selected is not None and selected["site"] != site["site"]:
            selected = None
        if selected is None:
            selected = _combine({"observation_id": None, "analysis_id": None, "observed_at": None, "url": site["site"],
                                 "result": None, "assets": [], "analyzed_at": None, "history": []})
        if selected["result"] is None:
            selected = {**selected, "triage": {"state": "not_analyzed", "reasons": ["not_analyzed"]}}
        site["front"] = selected
        site["front_observations"] = rows
    visible = {site.get("site_id", site["site"]): site["front"]["triage"]["state"] for site in state.get("sites", [])}
    state["front"] = {"analyzer_version": FRONT_ANALYZER_VERSION, **report["summary"], "visible_sites": len(visible),
                      "visible_triage_states": dict(Counter(visible.values()))}
    return state


def create_front_check(store, parent_batch_id, site_ids):
    """Explicit check of 1–10 existing identities, using refresh validation."""
    return create_refresh(store, parent_batch_id, site_ids, source="front_check")


def _front_batch(store, batch_id):
    batch = _refresh_batch(store, batch_id)
    if batch["source"] != "front_check":
        raise ValueError("Le lot n'est pas une vérification front explicite")
    return batch


def _enqueue_assets(store, batch_id):
    for row in _client_rows(store, batch_id):
        if row["observation_id"] is None:
            continue
        for asset in critical_assets(_stored_page_for_analysis(store, row)):
            with store.transaction():
                task_id = store.enqueue(batch_id, row["agency_id"], asset["url"], "front_asset", priority=2,
                                        parent_task_id=row["task_id"], evidence={"kind": "declared_front_asset",
                                        "observation_id": row["observation_id"], **asset})
                store.db.execute("""INSERT OR IGNORE INTO front_assets(observation_id,asset_task_id,kind,source_url,locator,url)
                                    VALUES (?,?,?,?,?,?)""", (row["observation_id"], task_id, asset["kind"], asset["source_url"], asset["locator"], asset["url"]))


def _recent_asset_refusal(store, url):
    rows = []
    for row in store.rows("SELECT id,observed_at,facts_json FROM front_assets WHERE url=? AND facts_json IS NOT NULL", (url,)):
        facts = json.loads(row["facts_json"])
        if facts.get("profile") != "direct":
            continue
        refusal = _is_refusal(facts)
        date = _date(facts.get("fetched_at") or row["observed_at"])
        fallback = datetime.max if refusal else datetime.min
        rows.append((date or fallback.replace(tzinfo=timezone.utc), row["id"], row, facts))
    for _, _, row, facts in sorted(rows, key=lambda item: item[:2], reverse=True):
        if not _is_refusal(facts):
            if facts.get("status") == 200 and not facts.get("error") and not facts.get("external_redirect"):
                return None
            continue
        date = _date(facts.get("fetched_at") or row["observed_at"])
        if date is not None and date < datetime.now(timezone.utc) - timedelta(hours=REFUSAL_HOURS):
            return None
        facts["reused_asset_id"] = row["id"]
        facts["refresh_deferred"] = "Refus ou règle d'accès conservé pendant 48 heures"
        return facts
    return None


def _asset_source_available(store, task_id):
    """Do not resume fresh resource requests from expired parent HTML."""
    for row in store.rows("""SELECT o.raw_expires_at,o.page_json FROM front_assets a
                             JOIN observations o ON o.id=a.observation_id WHERE a.asset_task_id=?""", (task_id,)):
        expiry = _date(row["raw_expires_at"])
        if expiry is not None and expiry > datetime.now(timezone.utc) and not json.loads(row["page_json"]).get("raw_expired"):
            return True
    return False


def _record_asset(store, task, page):
    # No raw CSS/JS body or generic observations row: only minimal HTTP facts.
    facts = {key: value for key, value in page.items() if key in _ASSET_FACT_KEYS}
    facts.setdefault("requested_url", task["url"])
    facts.setdefault("final_url", task["url"])
    facts.setdefault("profile", "direct")
    with store.transaction():
        results = []
        for asset in store.rows("SELECT * FROM front_assets WHERE asset_task_id=? AND facts_json IS NULL", (task["id"],)):
            result = _asset_result(asset, {**page, **facts})
            # Preserve an observed challenge even though its untrusted HTML is
            # deliberately discarded, so a later batch honors the refusal.
            if result["public_state"]["state"] == "blocked" and not _is_refusal(facts):
                facts["error"] = result["public_state"]["reason"]
            store.db.execute("UPDATE front_assets SET observed_at=?,recorded_at=?,facts_json=?,result_json=? WHERE id=? AND facts_json IS NULL",
                             (page.get("fetched_at"), now(), dumps(facts), dumps(result), asset["id"]))
            results.append(result)
        blocked = any(result["public_state"]["state"] in {"unknown", "blocked", "partial"} for result in results)
        for origin, delay in page.get("crawl_delays", {}).items():
            host = urlsplit(origin).hostname
            store.db.execute("INSERT INTO host_limits(host,last_start,delay_seconds) VALUES (?,0,?) ON CONFLICT(host) DO UPDATE SET delay_seconds=MAX(delay_seconds,excluded.delay_seconds)", (host, max(1.05, delay)))
        for request in store.rows("SELECT DISTINCT url FROM http_calls WHERE task_id=?", (task["id"],)):
            store.db.execute("UPDATE host_limits SET last_start=MAX(last_start,?) WHERE host=?", (time.time(), urlsplit(request["url"]).hostname))
        store.db.execute("UPDATE tasks SET state=?,error=?,updated_at=? WHERE id=?", ("blocked" if blocked else "done", facts.get("error"), now(), task["id"]))


def run_front_check(store, batch_id, collector=collect_page, progress=print, stop_after=None):
    """Resume HTML and declared resources under one persistent refresh budget."""
    _front_batch(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    before = store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client'", (batch_id,))["n"]
    refreshed = run_refresh(store, batch_id, collector=collector, progress=progress, stop_after=stop_after)
    local_started = time.monotonic()
    analyses = analyze_front_batch(store, batch_id)
    _enqueue_assets(store, batch_id)
    with store.transaction():
        store.db.execute("UPDATE batches SET elapsed_seconds=elapsed_seconds+? WHERE id=?", (time.monotonic() - local_started, batch_id))
    after = store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='client'", (batch_id,))["n"]
    quota = None if stop_after is None else max(0, stop_after - (after - before))
    pending_html = store.one("SELECT id FROM tasks WHERE batch_id=? AND kind='client' AND state IN ('pending','running') LIMIT 1", (batch_id,))
    if refreshed["batch"]["state"] == "limited" or pending_html or quota == 0:
        state = "limited" if refreshed["batch"]["state"] == "limited" else "paused" if front_report(store, batch_id)["resume_required"] else "complete"
        with store.transaction():
            store.db.execute("UPDATE batches SET state=? WHERE id=?", (state, batch_id))
        return {**store.summary(batch_id), "front": front_report(store, batch_id), "analyses_created": analyses["analyses_created"], "limit_reason": refreshed["limit_reason"]}

    batch = _front_batch(store, batch_id)
    config, started = batch["config"], time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    processed, state, limit_reason = 0, "complete", None

    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise BudgetExceeded("Durée totale de la vérification front atteinte")
        return value

    try:
        with store.transaction():
            store.db.execute("UPDATE batches SET active_started_at=?,state='running' WHERE id=?", (time.time(), batch_id))
        while True:
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND kind='front_asset' AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if task is None:
                break
            remaining()
            page = (_recent_asset_refusal(store, task["url"]) if _asset_source_available(store, task["id"])
                    else {"error": "HTML source absent ou expiré ; créer une nouvelle vérification front", "not_observed": True})
            get_count = store.one("SELECT COUNT(*) AS n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and get_count >= config["max_gets"]:
                raise BudgetExceeded("Budget GET de la vérification front atteint")
            if task["attempts"] >= 2:
                _record_asset(store, task, {"error": "Plafond de tentatives atteint", "not_observed": True})
                continue
            with store.transaction():
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress("[%s] ressource front %s" % (batch_id, task["url"]))
            if page is None:
                asset = store.one("SELECT kind FROM front_assets WHERE asset_task_id=? ORDER BY id LIMIT 1", (task["id"],))
                page = collector(task["url"], seconds=min(config["task_seconds"], remaining()),
                                 max_requests=min(18, config["max_gets"] - get_count),
                                 before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]),
                                 accept=CSS_ACCEPT if asset["kind"] == "stylesheet" else SCRIPT_ACCEPT)
            _record_asset(store, task, page)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if quota is not None and processed >= quota:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
                break
    except BudgetExceeded as error:
        state, limit_reason = "limited", str(error)
        progress(limit_reason)
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    return {**store.summary(batch_id), "front": front_report(store, batch_id), "analyses_created": analyses["analyses_created"], "limit_reason": limit_reason}
