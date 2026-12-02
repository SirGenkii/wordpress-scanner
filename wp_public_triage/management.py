"""Durable web requests, separate from collection and human qualification.

Small metadata records can be queued while the collector owns its runner lock.
Only the worker creates collection children or invokes a transport.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import uuid

from .business import business_configuration
from .campaigns import campaign_configuration
from .paths import DEFAULT_PAGES_PER_SITE, MAX_PAGES_PER_SITE
from .storage import HARD_MAX_API_CALLS, dumps, fingerprint, now


PREFIX = "management_job:"
VERSION = "management-1"
FINISHED = {"complete", "limited", "cancelled"}
ACTIVE = {"queued", "running", "pausing", "cancelling", "waiting"}
ID = re.compile(r"[0-9a-f]{32}\Z")
PLAN_ID = re.compile(r"[0-9a-f]{12}\Z")
MAX_JOBS = 1000
MAX_NAME = 100
LIMIT_MAX = {"max_api_calls": HARD_MAX_API_CALLS, "max_gets": 300,
             "max_seconds": 600, "task_seconds": 20, "pages_per_site": MAX_PAGES_PER_SITE}


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_NAME or any(ord(c) < 32 for c in value):
        raise ValueError("Nom requis, limité à 100 caractères")
    return value.strip()


def _limit_ceiling(store):
    from .provider_settings import get_limits
    default = get_limits(store)
    return {**LIMIT_MAX, "max_api_calls": min(HARD_MAX_API_CALLS, default["max_api_calls_per_campaign"]),
            "max_gets": min(300, default["max_gets_per_campaign"]),
            "max_seconds": min(600, default["max_seconds_per_campaign"]),
            "pages_per_site": min(MAX_PAGES_PER_SITE, default["max_pages_per_site"])}


def _limits(store, supplied=None):
    ceiling = _limit_ceiling(store)
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict) or set(supplied) - set(ceiling):
        raise ValueError("Limites de campagne non reconnues")
    result = dict(ceiling)
    result["pages_per_site"] = min(DEFAULT_PAGES_PER_SITE, ceiling["pages_per_site"])
    for key, value in supplied.items():
        if type(value) is not int or not 1 <= value <= ceiling[key]:
            raise ValueError("Limite de campagne hors des bornes autorisées : " + key)
        result[key] = value
    result["task_seconds"] = min(result["task_seconds"], result["max_seconds"])
    return result


def _payload(value, allowed):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError("Paramètres de tâche non reconnus")


def _save(store, job):
    job["updated_at"] = now()
    store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (PREFIX + job["id"], dumps(job)))


def get_job(store, job_id):
    if not isinstance(job_id, str) or ID.fullmatch(job_id) is None:
        raise ValueError("Identifiant de tâche invalide")
    row = store.one("SELECT value FROM metadata WHERE key=?", (PREFIX + job_id,))
    if row is None:
        raise ValueError("Tâche inconnue")
    job = json.loads(row["value"])
    if job.get("version") != VERSION or job.get("id") != job_id:
        raise ValueError("Version de tâche non reconnue")
    return job


def _request_key(payload):
    key = payload.get("idempotency_key")
    if key is not None and (not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key) is None):
        raise ValueError("Clé d'idempotence invalide")
    return key


def _request_signature(kind, payload):
    return fingerprint(kind, {key: value for key, value in payload.items() if key != "idempotency_key"})


def _replay(store, kind, payload):
    key = _request_key(payload)
    if key:
        retained = store.one("SELECT value FROM metadata WHERE key=?", ("management_request:" + fingerprint(key),))
        if retained:
            saved = json.loads(retained["value"])
            if saved.get("signature") != _request_signature(kind, payload):
                raise ValueError("Cette clé d'idempotence désigne déjà une autre demande")
            return get_job(store, saved["job_id"])
    return None


def _new(store, kind, name, payload, *, dedup=None, idempotency_key=None, request_signature=None):
    with store.transaction():
        request_key = "management_request:" + fingerprint(idempotency_key) if idempotency_key else None
        signature = request_signature or fingerprint(kind, name, payload)
        if request_key:
            row = store.one("SELECT value FROM metadata WHERE key=?", (request_key,))
            if row:
                retained = json.loads(row["value"])
                if retained.get("signature") != signature:
                    raise ValueError("Cette clé d'idempotence désigne déjà une autre demande")
                return get_job(store, retained["job_id"])
        def remember(job):
            if request_key:
                store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", (
                    request_key, dumps({"job_id": job["id"], "signature": signature, "created_at": now()})))
            return job
        jobs = _jobs(store)
        if dedup is not None:
            # Startup adopts existing plans before the worker recovers a
            # maintenance interruption. Keep that resumable request's identity.
            previous = next((job for job in jobs if job.get("dedup") == dedup and (
                job["state"] in ACTIVE | {"paused"}
                or job["state"] == "interrupted" and job.get("requested_state") == "running")), None)
            if previous:
                return remember(previous)
        if sum(job["state"] in ACTIVE | {"paused", "interrupted", "error"} for job in jobs) >= MAX_JOBS:
            raise ValueError("La file contient déjà trop de tâches non terminées")
        stamp = now()
        job = {"version": VERSION, "id": uuid.uuid4().hex, "kind": kind, "name": name,
               "state": "queued", "requested_state": "running", "created_at": stamp,
               "updated_at": stamp, "started_at": None, "finished_at": None,
               "payload": payload, "result": None, "error": None, "worker": None,
               "checkpoints": 0}
        if dedup is not None:
            job["dedup"] = dedup
        _save(store, job)
        return remember(job)


def create_campaign(store, payload):
    _payload(payload, {"name", "channel", "provider", "profile", "cities", "activity", "category", "technology", "result_limit", "limits", "idempotency_key"})
    request_key = _request_key(payload)
    previous = _replay(store, "campaign", payload)
    if previous:
        return previous
    name = _name(payload.get("name"))
    channel = payload.get("channel", "agency")
    if not isinstance(channel, str):
        raise ValueError("Canal de campagne invalide")
    provider = payload.get("provider", "dataforseo")
    if provider not in ("dataforseo", "firecrawl"):
        raise ValueError("Fournisseur de recherche invalide")
    firecrawl = provider == "firecrawl"
    if firecrawl and channel not in {"agency", "business"}:
        raise ValueError("Firecrawl prend en charge les campagnes d’agences et d’entreprises par ville")
    if channel in {"business_listings", "technology"}:
        from .database_discovery import VERSION as database_contract, database_discovery_configuration
        if set(payload) & {"profile", "cities", "activity"}:
            raise ValueError("Cette source utilise ses filtres nationaux dédiés")
        limits = _limits(store, payload.get("limits"))
        request = {"source": channel, "category": payload.get("category"),
                   "technology": payload.get("technology"), "limit": payload.get("result_limit", 50)}
        config = database_discovery_configuration(**request, max_api_calls=limits["max_api_calls"])
        steps = [{"kind": "business", "city": config["city"], "activity": config["activity"],
                  "database_request": request, "database_contract": database_contract}]
        clean = {"channel": channel, "category": request["category"], "technology": request["technology"],
                 "result_limit": request["limit"], "activity": config["activity"], "cities": [],
                 "country": "France", "language": "fr", "steps": steps, "limits": limits}
        return _new(store, "campaign", name, clean,
                    dedup="campaign:" + dumps({"steps": steps, "limits": limits}), idempotency_key=request_key,
                    request_signature=_request_signature("campaign", payload))
    if set(payload) & ({"category", "technology"} if firecrawl else {"category", "technology", "result_limit"}):
        raise ValueError("Filtres réservés aux sources de données d'entreprises ou de technologies")
    if channel == "profile":
        from .discovery_profiles import build_profile_requests, discovery_profile_configuration
        requests = build_profile_requests(payload.get("profile"), payload.get("activity"), payload.get("cities"))
        limits = _limits(store, payload.get("limits"))
        steps = []
        for request in requests:
            config = discovery_profile_configuration(request, max_api_calls=limits["max_api_calls"])
            steps.append({"kind": "business", "city": config["city"], "activity": config["activity"],
                          "discovery_request": request})
        clean = {"channel": "profile", "profile": payload["profile"],
                 "activity": requests[0]["activity"],
                 "cities": list(dict.fromkeys(request["city"] for request in requests if request["city"])),
                 "country": "France", "language": "fr", "steps": steps, "limits": limits}
        return _new(store, "campaign", name, clean,
                    dedup="campaign:" + dumps({"steps": steps, "limits": limits}), idempotency_key=request_key,
                    request_signature=_request_signature("campaign", payload))
    if channel not in {"agency", "business"} or (payload.get("profile") is not None and payload.get("profile") != ""):
        raise ValueError("Canal ou profil de campagne invalide")
    cities = payload.get("cities")
    if not isinstance(cities, list) or not 1 <= len(cities) <= 12:
        raise ValueError("Indiquer de une à douze villes")
    normalized = []
    for city in cities:
        clean = campaign_configuration([city])["cities"][0]
        if clean.casefold() not in {value.casefold() for value in normalized}:
            normalized.append(clean)
    activity = None
    if channel == "business":
        activity = business_configuration(normalized[0], payload.get("activity"))["activity"]
        steps = [{"kind": "business", "city": city, "activity": activity} for city in normalized]
    else:
        if payload.get("activity") is not None and payload.get("activity") != "":
            raise ValueError("Une recherche d'agences n'utilise pas de métier")
        steps = []
        group_size = 1 if firecrawl else 3
        for start in range(0, len(normalized), group_size):
            index = len(steps)
            # Validate the joined geographic label before storing a request.
            group = campaign_configuration(normalized[start:start + group_size])["cities"]
            steps.extend([{"kind": "search", "cities": group}, {"kind": "grow", "from_step": index}])
    limits = _limits(store, payload.get("limits"))
    clean = {"channel": channel, "cities": normalized, "activity": activity,
             "steps": steps, "limits": limits}
    if firecrawl:
        from .firecrawl import DEFAULT_RESULTS, credit_ceiling
        result_limit = payload.get("result_limit", DEFAULT_RESULTS)
        credit_ceiling(result_limit)
        clean.update(provider=provider, result_limit=result_limit)
        for step in steps:
            if step["kind"] in {"search", "business"}:
                step.update(provider=provider, result_limit=result_limit)
    return _new(store, "campaign", name, clean,
                dedup="campaign:" + dumps({"steps": steps, "limits": limits}), idempotency_key=request_key,
                request_signature=_request_signature("campaign", payload))


def discovery_profiles_catalog(*, profile=None, activity=None, cities=None):
    """Explain exact finite paid scopes without consulting a provider or DB."""
    from decimal import Decimal
    from .dataforseo import standard_search_cost
    from .discovery_profiles import profile_catalog, build_profile_requests, discovery_profile_configuration
    result = {"profiles": profile_catalog(), "country": "France", "language": "fr", "max_cities": 12}
    if profile is not None:
        requests = build_profile_requests(profile, activity, cities)
        cost = sum((standard_search_cost(discovery_profile_configuration(request).get("search_preset"))
                    for request in requests), Decimal("0"))
        places = list(dict.fromkeys(request["city"] for request in requests if request["city"]))
        result["preview"] = {"queries": [request["query"] for request in requests],
            "scope_label": ", ".join(places) if places else "France — sans ville imposée",
            "query_count": len(requests), "nominal_cost_usd": format(cost, "f"),
            "cost_notice": "Estimation des soumissions Google Standard, 10 résultats par requête ; les coûts retournés par le fournisseur et les plafonds communs restent appliqués."}
    return result


def create_recheck(store, payload):
    _payload(payload, {"site_id", "mode", "limits", "idempotency_key"})
    request_key = _request_key(payload)
    previous = _replay(store, "recheck", payload)
    if previous:
        return previous
    site_id, mode = payload.get("site_id"), payload.get("mode", "paths")
    if type(site_id) is not int or site_id < 1:
        raise ValueError("Identifiant de site requis")
    site = store.one("SELECT identity_key FROM sites WHERE id=?", (site_id,))
    if site is None:
        raise ValueError("Site inconnu")
    if mode not in {"paths", "front", "refresh"}:
        raise ValueError("Type de revérification invalide")
    clean = {"site_id": site_id, "mode": mode, "limits": _limits(store, payload.get("limits"))}
    return _new(store, "recheck", "Revérifier " + site["identity_key"], clean,
                dedup="recheck:" + dumps(clean), idempotency_key=request_key,
                request_signature=_request_signature("recheck", payload))


def create_export(store, payload):
    _payload(payload, {"scope", "site_id", "campaign_id", "include_html", "idempotency_key"})
    request_key = _request_key(payload)
    previous = _replay(store, "export", payload)
    if previous:
        return previous
    scope = payload.get("scope", "all")
    if scope not in {"all", "site", "campaign"}:
        raise ValueError("Périmètre d'export invalide")
    html = payload.get("include_html", False)
    if type(html) is not bool:
        raise ValueError("L'option de preuves HTML doit être booléenne")
    clean = {"scope": scope, "include_html": html}
    if scope == "site":
        site_id = payload.get("site_id")
        if type(site_id) is not int or site_id < 1 or not store.one("SELECT id FROM sites WHERE id=?", (site_id,)):
            raise ValueError("Site inconnu")
        clean["site_id"] = site_id
    elif scope == "campaign":
        campaign_id = payload.get("campaign_id")
        _campaign_reference(store, campaign_id)
        clean["campaign_id"] = campaign_id
    elif payload.get("site_id") is not None or payload.get("campaign_id") is not None:
        raise ValueError("L'export global n'utilise pas de sélection supplémentaire")
    return _new(store, "export", "Export " + scope + (" avec preuves HTML" if html else " pour analyse"), clean,
                dedup="export:" + dumps(clean), idempotency_key=request_key,
                request_signature=_request_signature("export", payload))


def _campaign_reference(store, campaign_id):
    if isinstance(campaign_id, str) and PLAN_ID.fullmatch(campaign_id):
        key, kind = "corpus_expansion:" + campaign_id, "expansion"
    elif (isinstance(campaign_id, str) and campaign_id.startswith("research:")
          and re.fullmatch(r"research:[A-Za-z0-9_-]{1,100}", campaign_id)):
        key, kind = campaign_id, "research"
    else:
        raise ValueError("Identifiant de campagne invalide")
    row = store.one("SELECT value FROM metadata WHERE key=?", (key,))
    if row is None:
        raise ValueError("Campagne inconnue")
    manifest = json.loads(row["value"])
    if not isinstance(manifest.get("steps"), list):
        raise ValueError("Manifeste de campagne non reconnu")
    return key, kind, manifest


def enqueue_existing_campaign(store, campaign_id):
    key, kind, manifest = _campaign_reference(store, campaign_id)
    if manifest.get("discovery_provider") == "firecrawl" and manifest.get("managed_job_id"):
        return job_action(store, manifest["managed_job_id"], "resume")
    if manifest.get("state") == "complete":
        raise ValueError("Cette campagne est déjà terminée")
    payload = {"metadata_key": key, "campaign_id": campaign_id}
    name = manifest.get("label") or ("Collecte WordPress existante" if kind == "research" else "Reprise d'une campagne enregistrée")
    return _new(store, kind, name, payload, dedup="existing:" + key)


def _jobs(store):
    result = []
    for row in store.db.execute("SELECT value FROM metadata WHERE key LIKE ? ORDER BY key", (PREFIX + "%",)):
        job = json.loads(row["value"])
        if job.get("version") == VERSION:
            result.append(job)
    return sorted(result, key=lambda item: (item["created_at"], item["id"]), reverse=True)


def _public(job):
    result = {key: value for key, value in job.items() if key not in {"dedup"}}
    lane = result.get("provider_lane")
    if isinstance(lane, dict) and isinstance(lane.get("worker"), dict):
        from .monitoring import process_worker_probe
        result["provider_lane"] = {**lane, "worker": {**lane["worker"],
            "confirmed_running": process_worker_probe(lane["worker"])["confirmed_running"]}}
    return result


def list_jobs(store, *, limit=100):
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Limite de liste invalide")
    jobs = _jobs(store)
    return {"version": VERSION, "generated_at": now(), "jobs": [_public(job) for job in jobs[:limit]],
            "total": len(jobs), "truncated": len(jobs) > limit,
            "pause_notice": "Une pause ou annulation prend effet au prochain checkpoint du travail en cours."}


def job_action(store, job_id, action):
    if action not in {"pause", "resume", "cancel"}:
        raise ValueError("Action de tâche inconnue")
    with store.transaction():
        job = get_job(store, job_id)
        state = job["state"]
        if state == "limited" and action == "resume":
            from .path_continuation import pending_path_count
            pending = 0
            for entry in job.get("path_campaigns", []):
                row = store.one("SELECT value FROM metadata WHERE key=?", ("anomaly_campaign:" + entry["id"],))
                if row:
                    for group in json.loads(row["value"]).get("groups", []):
                        if group.get("state") == "limited" and group.get("batch_id"):
                            pending += pending_path_count(store, group["batch_id"], limits=_limit_ceiling(store))
            if not pending:
                raise ValueError("Aucune page restante admissible dans ces parcours au plafond actuel ; les limites de découverte nécessitent une nouvelle campagne explicite")
            job["continuation_requested"] = {"requested_at": now(), "limits": _limit_ceiling(store), "pending_pages": pending}
            job.update(requested_state="running", state="queued", error=None, finished_at=None)
            job.pop("not_before", None)
            job.pop("waiting_reason", None)
            _save(store, job)
            return _public(job)
        if state in FINISHED:
            raise ValueError("Cette tâche est déjà terminée ; créer une nouvelle demande si nécessaire")
        if action == "pause":
            job["requested_state"] = "paused"
            job["state"] = "pausing" if state in {"running", "pausing", "cancelling"} else "paused"
        elif action == "cancel":
            job["requested_state"] = "cancelled"
            job["state"] = "cancelling" if state in {"running", "pausing", "cancelling"} else "cancelled"
            if job["state"] == "cancelled":
                job["finished_at"] = now()
        else:
            job.pop("not_before", None)
            job.pop("waiting_reason", None)
            if isinstance(job.get("provider_lane"), dict):
                job["provider_lane"].pop("not_before", None)
                for entry in job["provider_lane"].get("batches", {}).values():
                    entry.pop("not_before", None)
            if state in {"running", "pausing", "cancelling"}:
                job["requested_state"], job["state"] = "running", "running"
            else:
                job.update(requested_state="running", state="queued", error=None, finished_at=None)
        _save(store, job)
    return _public(job)


def list_campaigns(store, *, limit=100):
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Limite de liste invalide")
    from .campaign_tracking import campaign_tracking

    jobs = _jobs(store)
    by_id = {job["id"]: job for job in jobs}
    by_key, by_plan = {}, {}
    # _jobs is newest first. An active wrapper takes priority over an old
    # cancelled, completed or limited wrapper for the same persisted plan.
    for job in sorted(jobs, key=lambda item: item["state"] not in ACTIVE | {"paused"}):
        if job["kind"] in {"research", "expansion"} and job["payload"].get("metadata_key"):
            by_key.setdefault(job["payload"]["metadata_key"], job)
        if job.get("campaign_id"):
            by_plan.setdefault(job["campaign_id"], job)
    tracking_inputs, manifest_cache = {}, {}
    campaigns = []
    for row in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'corpus_expansion:%' OR key LIKE 'research:%'"):
        manifest = json.loads(row["value"])
        if not isinstance(manifest.get("steps"), list):
            continue
        steps = manifest["steps"]
        key = row["key"]
        campaign_id = key if key.startswith("research:") else key.split(":", 1)[1]
        job = by_key.get(key) or by_plan.get(campaign_id)
        owner_id = manifest.get("managed_job_id")
        owner = by_id.get(owner_id) if isinstance(owner_id, str) else None
        if owner and (owner.get("campaign_id") == campaign_id or owner.get("payload", {}).get("metadata_key") == key):
            job = owner
        tracking_inputs[campaign_id] = (manifest, job)
        manifest_cache[key] = manifest
        details = {}
        provider = job.get("payload", {}).get("provider") if job else manifest.get("discovery_provider")
        if provider == "firecrawl":
            from .firecrawl import campaign_credits
            details["firecrawl_credits"] = campaign_credits(store, [step["batch_id"] for step in steps
                                                                  if step.get("provider") == provider and step.get("batch_id")])
        campaigns.append({"id": campaign_id, "name": job["name"] if job else manifest.get("label", campaign_id),
                          **details,
                          "kind": "research" if key.startswith("research:") else "expansion",
                          "state": manifest.get("state", "unknown"), "created_at": manifest.get("created_at"),
                          "updated_at": manifest.get("updated_at"), "current_step": manifest.get("current_step"),
                          "steps_total": len(steps),
                          "steps_finished": sum(step.get("state") in {"complete", "limited", "not_observed"} for step in steps),
                          "job_id": job["id"] if job else None,
                          "job_state": job["state"] if job else None,
                          "channel": job.get("payload", {}).get("channel") if job else manifest.get("discovery_channel"),
                          "provider": provider or "dataforseo",
                          "profile": job.get("payload", {}).get("profile") if job else manifest.get("discovery_profile"),
                          "activity": job.get("payload", {}).get("activity") if job else None,
                          "cities": job.get("payload", {}).get("cities", []) if job else [],
                          "category": job.get("payload", {}).get("category") if job else manifest.get("discovery_category"),
                          "technology": job.get("payload", {}).get("technology") if job else manifest.get("discovery_technology"),
                          "result_limit": job.get("payload", {}).get("result_limit") if job else manifest.get("discovery_result_limit"),
                          "steps": [{key: value for key, value in step.items() if key in
                                     {"kind", "state", "cities", "city", "activity", "batch_id", "from_step", "checked_at", "discovery_request", "database_request"}}
                                    for step in steps]})
    # Requests not yet turned into a manifest remain visible as queued campaigns.
    for job in jobs:
        if job["kind"] == "campaign" and not job.get("campaign_id"):
            tracking_inputs[job["id"]] = ({}, job)
            campaigns.append({"id": None, "name": job["name"], "kind": job["payload"]["channel"],
                              "channel": job["payload"]["channel"], "profile": job["payload"].get("profile"),
                              "provider": job["payload"].get("provider", "dataforseo"),
                              "activity": job["payload"].get("activity"), "cities": job["payload"].get("cities", []),
                              "category": job["payload"].get("category"), "technology": job["payload"].get("technology"),
                              "result_limit": job["payload"].get("result_limit"),
                              "state": job["state"], "created_at": job["created_at"], "updated_at": job["updated_at"],
                              "steps_total": len(job["payload"]["steps"]), "steps_finished": 0,
                              "job_id": job["id"], "job_state": job["state"], "steps": []})
    campaigns.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    visible = campaigns[:limit]
    for item in visible:
        manifest, job = tracking_inputs[item["id"] or item["job_id"]]
        item["tracking"] = campaign_tracking(store, manifest, job, cache=manifest_cache)
    return {"version": VERSION, "generated_at": now(), "campaigns": visible,
            "total": len(campaigns), "truncated": len(campaigns) > limit}


def list_exports(store, *, limit=50):
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Limite de liste invalide")
    jobs = [job for job in _jobs(store) if job["kind"] == "export"]
    return {"version": VERSION, "generated_at": now(), "exports": [_public(job) for job in jobs[:limit]],
            "total": len(jobs), "truncated": len(jobs) > limit}
