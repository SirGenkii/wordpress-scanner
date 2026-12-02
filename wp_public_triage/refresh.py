"""Actualisation explicite d'URL clientes connues, avec provenance et budgets.

Ce parcours ne découvre aucune agence, n'invente aucune référence et n'appelle
aucun fournisseur. Chaque actualisation ajoute son lot et ses observations ;
les preuves et décisions du corpus d'origine restent attachées aux mêmes sites.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
import time

from .collection import collect_page
from .pipeline import RequestReservation, record_page
from .qualification import qualification_report, qualify_batch
from .storage import BudgetExceeded, microusd, now, site_key, usd


REFRESH_LIMITS = {"max_sites": 10, "max_gets": 60, "max_seconds": 180, "task_seconds": 30}
REFUSAL_HOURS = 48


def _date(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def _is_refusal(page, extraction=None):
    error = str(page.get("error") or "")
    return bool(page.get("status") in {401, 403, 407, 429, 451} or page.get("challenge")
                or (extraction or {}).get("coverage", {}).get("challenge")
                or re.search(r"robots\.txt|challenge anti-robot|accès (?:interdit|limité)|refus HTTP (?:401|403|407|429|451)", error, re.I))


def _known_client_observations(store):
    rows = []
    for row in store.rows("""SELECT t.id AS task_id,t.batch_id,t.agency_id,t.url,
                                  o.id AS observation_id,o.observed_at,o.page_json
                           FROM tasks t JOIN observations o ON o.task_id=t.id
                           WHERE t.kind='client' ORDER BY o.id"""):
        row["site"] = site_key(row["url"])
        rows.append(row)
    return rows


def _refresh_origin(possible, source):
    # A path check starts from a homepage only when that exact URL has already
    # been received. A later broken service URL must not hide those known links.
    if source == "path_check":
        from urllib.parse import urlsplit
        homes = [row for row in possible if urlsplit(row["url"]).path == "/"
                 and not urlsplit(row["url"]).query
                 and json.loads(row["page_json"]).get("status") == 200
                 and not json.loads(row["page_json"]).get("error")]
        possible = homes or possible
    return max(possible, key=lambda row: (_date(row["observed_at"]) or datetime.min.replace(tzinfo=timezone.utc), row["observation_id"]))


def _create_global_refresh(store, parent_batch_id, selected_ids, source, parent=None):
    """One explicit selection, several real source contexts, one shared budget."""
    inherited = None
    if parent is not None:
        if parent["source"] not in {"refresh", "front_check", "browser", "path_check"}:
            raise ValueError("Le parent global n'est pas un lot de contrôle explicite")
        inherited = {item["site_id"]: item for item in parent["config"]["refresh_selections"]}
        if not set(selected_ids) <= set(inherited):
            raise ValueError("Le site sélectionné ne fait pas partie du contrôle global parent")
    sources = _known_client_observations(store)
    business_eligibility, selections = {}, []
    for site_id in selected_ids:
        site = store.one("SELECT identity_key FROM sites WHERE id=?", (site_id,))
        allowed = set(inherited[site_id]["provenance_batch_ids"]) if inherited is not None else None
        claims = store.rows("""SELECT c.id AS claim_id,r.id AS relation_id,r.agency_id,
                                      o.id AS observation_id,t.id AS task_id,t.batch_id
                               FROM claims c JOIN relations r ON r.id=c.relation_id
                               JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id
                               WHERE r.site_id=? AND COALESCE((SELECT state FROM claim_assessments
                               WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active' ORDER BY c.id""", (site_id,))
        claims = [row for row in claims if allowed is None or row["batch_id"] in allowed]
        businesses = []
        for target in store.rows("SELECT * FROM business_targets WHERE site_id=? ORDER BY id", (site_id,)):
            if allowed is not None and target["batch_id"] not in allowed:
                continue
            if target["batch_id"] not in business_eligibility:
                from .business import business_report
                business_eligibility[target["batch_id"]] = {row["target_id"] for row in business_report(store, target["batch_id"])["targets"]}
            if target["id"] in business_eligibility[target["batch_id"]]:
                businesses.append(target)
        if not site or (not claims and not businesses):
            raise ValueError("Le site sélectionné n'a pas de provenance active dans le corpus autorisé")
        possible = [row for row in sources if row["site"] == site["identity_key"]]
        if inherited is not None:
            previous = inherited[site_id]
            possible = [row for row in possible if row["batch_id"] in allowed or row["batch_id"] == parent["id"]
                        or (row["task_id"] == previous["origin_task_id"] and row["observation_id"] == previous["origin_observation_id"])]
        if not possible:
            raise ValueError("Le site sélectionné ne possède aucune URL cliente déjà observée")
        origin = _refresh_origin(possible, source)
        business_sources = []
        for target in businesses:
            business_sources.extend({**row, "target_id": target["id"]} for row in store.rows("""
                SELECT DISTINCT o.id AS observation_id,t.id AS task_id,t.batch_id
                FROM business_assessments a JOIN observations o ON o.id=a.observation_id
                JOIN tasks t ON t.id=o.task_id WHERE a.target_id=? ORDER BY o.id
            """, (target["id"],)))
        provenance_ids = sorted({row["batch_id"] for row in claims} | {row["batch_id"] for row in businesses})
        selections.append({"site_id": site_id, "site": site["identity_key"], "url": origin["url"],
                           "agency_id": origin["agency_id"], "origin_task_id": origin["task_id"],
                           "origin_observation_id": origin["observation_id"], "origin_batch_id": origin["batch_id"],
                           "provenance_batch_ids": provenance_ids,
                           "relation_ids": sorted({row["relation_id"] for row in claims}),
                           "claim_ids": [row["claim_id"] for row in claims], "claim_sources": claims,
                           "business_target_id": businesses[0]["id"] if len(businesses) == 1 else None,
                           "business_target_ids": [row["id"] for row in businesses],
                           "business_targets": businesses, "business_sources": business_sources})
    provenance_ids = sorted({batch_id for selected in selections for batch_id in selected["provenance_batch_ids"]})
    parents = [store.batch(batch_id) for batch_id in provenance_ids]
    countries = {batch["config"].get("country", "France") for batch in parents}
    languages = {batch["config"].get("language", "fr") for batch in parents}
    config = {"city": "Tous les sites", "country": next(iter(countries)) if len(countries) == 1 else "mixed",
              "language": next(iter(languages)) if len(languages) == 1 else "mixed",
              "max_cost_usd": usd(min(microusd(batch["config"]["max_cost_usd"]) for batch in parents)),
              "parent_batch_id": parent_batch_id, "provenance_batch_id": "all", "provenance_batch_ids": provenance_ids,
              "provenance_batches": [{"batch_id": batch["id"], "city": batch["city"], "source": batch["source"]} for batch in parents],
              "selection_scope": "global_corpus", "geography_policy": "per_site_provenance",
              "raw_retention_days": 30, "refusal_cache_hours": REFUSAL_HOURS,
              "refresh_selections": selections, **REFRESH_LIMITS}
    with store.transaction():
        batch_id = store.create_batch(config, source=source)
        for selected in selections:
            store.enqueue(batch_id, selected["agency_id"], selected["url"], "client", priority=1,
                          parent_task_id=selected["origin_task_id"], evidence={
                              "kind": "explicit_refresh", "selection_scope": "global_corpus", "parent_batch_id": parent_batch_id,
                              "site_id": selected["site_id"], "origin_observation_id": selected["origin_observation_id"],
                              "origin_batch_id": selected["origin_batch_id"], "provenance_batch_ids": selected["provenance_batch_ids"],
                              "relation_ids": selected["relation_ids"], "claim_ids": selected["claim_ids"],
                              "business_target_id": selected["business_target_id"], "business_target_ids": selected["business_target_ids"]})
            # Add source-observation edges without duplicating collection tasks.
            groups = {}
            for item in selected["claim_sources"] + selected["business_sources"]:
                key = (item["task_id"], item["observation_id"], item["batch_id"])
                group = groups.setdefault(key, {"claim_ids": [], "business_target_ids": []})
                if "claim_id" in item:
                    group["claim_ids"].append(item["claim_id"])
                if "target_id" in item:
                    group["business_target_ids"].append(item["target_id"])
            for (task_id, observation_id, origin_batch_id), evidence in groups.items():
                store.enqueue(batch_id, selected["agency_id"], selected["url"], "client", priority=1,
                              parent_task_id=task_id, evidence={"kind": "global_refresh_provenance", "site_id": selected["site_id"],
                              "source_batch_id": origin_batch_id, "source_observation_id": observation_id, **evidence})
    return batch_id


def create_refresh(store, parent_batch_id, site_ids, *, source="refresh"):
    """Créer un lot sans collecte depuis 1 à 10 identités connues.

    L'URL est choisie parmi les observations clientes déjà enregistrées. Une URL
    passée par un appelant n'est jamais admise comme destination de collecte.
    Le parent explicite ``all`` conserve plusieurs provenances dans un seul lot ;
    les anciens parents de découverte gardent leur périmètre et leur format.
    """
    if source not in {"refresh", "front_check", "path_check"}:
        raise ValueError("Source d'actualisation invalide")
    if (not isinstance(site_ids, (list, tuple)) or not 1 <= len(site_ids) <= REFRESH_LIMITS["max_sites"]
            or any(type(value) is not int or not 1 <= value <= 2 ** 63 - 1 for value in site_ids)):
        raise ValueError("Sélectionner de 1 à 10 identifiants de sites valides")
    selected_ids = list(dict.fromkeys(site_ids))
    parent = None if parent_batch_id == "all" else store.batch(parent_batch_id)
    if parent_batch_id == "all" or parent["config"].get("selection_scope") == "global_corpus":
        return _create_global_refresh(store, parent_batch_id, selected_ids, source, parent)
    provenance_batch_id = parent_batch_id
    if parent["source"] in {"refresh", "front_check"}:
        provenance_batch_id = parent["config"]["provenance_batch_id"]
        if not set(selected_ids) <= {selected["site_id"] for selected in parent["config"]["refresh_selections"]}:
            raise ValueError("Le site sélectionné ne fait pas partie de l'actualisation parente")
    sources = _known_client_observations(store)
    selections = []
    for site_id in selected_ids:
        site = store.one("SELECT identity_key FROM sites WHERE id=?", (site_id,))
        claims = store.rows("""SELECT c.id AS claim_id,r.id AS relation_id,r.agency_id
                               FROM claims c JOIN relations r ON r.id=c.relation_id
                               JOIN observations o ON o.id=c.observation_id
                               JOIN tasks t ON t.id=o.task_id
                               WHERE t.batch_id=? AND r.site_id=?
                               AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'
                               ORDER BY c.id""", (provenance_batch_id, site_id))
        business = store.one("SELECT * FROM business_targets WHERE batch_id=? AND site_id=?", (provenance_batch_id, site_id))
        if business and not claims:
            from .business import business_report
            if site_id not in {target["site_id"] for target in business_report(store, provenance_batch_id)["targets"]}:
                raise ValueError("Le site a été écarté de la découverte directe")
        if not site or (not claims and not business):
            raise ValueError("Le site sélectionné n'a pas de référence active dans le lot parent")
        possible = [row for row in sources if row["site"] == site["identity_key"]]
        if not possible:
            raise ValueError("Le site sélectionné ne possède aucune URL cliente déjà observée")
        # La date publique prime, puis l'identifiant départage les réutilisations.
        origin = _refresh_origin(possible, source)
        selections.append({"site_id": site_id, "site": site["identity_key"], "url": origin["url"],
                           "agency_id": origin["agency_id"], "origin_task_id": origin["task_id"],
                           "origin_observation_id": origin["observation_id"], "origin_batch_id": origin["batch_id"],
                           "relation_ids": sorted({row["relation_id"] for row in claims}),
                           "claim_ids": [row["claim_id"] for row in claims],
                           "business_target_id": business["id"] if business else None})
    config = {"city": parent["city"], "country": parent["config"].get("country", "France"),
              "language": parent["config"].get("language", "fr"),
              "max_cost_usd": parent["config"]["max_cost_usd"], "parent_batch_id": parent_batch_id,
              "provenance_batch_id": provenance_batch_id,
              "geography_policy": parent["config"].get("geography_policy", "observed_address"),
              "raw_retention_days": 30, "refusal_cache_hours": REFUSAL_HOURS,
              "refresh_selections": selections, **REFRESH_LIMITS}
    with store.transaction():
        batch_id = store.create_batch(config, source=source)
        for selected in selections:
            store.enqueue(batch_id, selected["agency_id"], selected["url"], "client", priority=1,
                          parent_task_id=selected["origin_task_id"], evidence={
                              "kind": "explicit_refresh", "parent_batch_id": parent_batch_id,
                              "site_id": selected["site_id"], "origin_observation_id": selected["origin_observation_id"],
                              "relation_ids": selected["relation_ids"], "claim_ids": selected["claim_ids"],
                              "business_target_id": selected.get("business_target_id")})
    return batch_id


def _refresh_batch(store, batch_id):
    batch = store.batch(batch_id)
    if batch["source"] not in {"refresh", "front_check"}:
        raise ValueError("Le lot n'est pas une actualisation explicite")
    config = batch["config"]
    for key, maximum in REFRESH_LIMITS.items():
        value = config.get(key)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Limite d'actualisation invalide : " + key)
    return batch


def _recent_refusal(store, url):
    """Le dernier refus public récent est réutilisé avec sa date originale.

    Une collecte réussie plus récente peut établir que l'accès est rétabli. Une
    date de refus indéchiffrable n'autorise pas une nouvelle tentative implicite.
    """
    records = []
    for row in store.rows("""SELECT o.id,o.observed_at,o.page_json,o.extraction_json
                             FROM observations o JOIN tasks t ON t.id=o.task_id
                             WHERE t.url=?""", (url,)):
        page = json.loads(row["page_json"])
        date = _date(page.get("fetched_at") or row["observed_at"])
        if page.get("profile") != "direct":
            continue
        refusal = _is_refusal(page, json.loads(row["extraction_json"]))
        # Un refus à date inconnue reste conservateur, jamais une autorisation.
        fallback = datetime.max if refusal else datetime.min
        records.append((date or fallback.replace(tzinfo=timezone.utc), row["id"], row, page))
    for date, _, row, page in sorted(records, key=lambda record: record[:2], reverse=True):
        refusal = _is_refusal(page, json.loads(row["extraction_json"]))
        if not refusal:
            # Seule une réponse effectivement observée établit le rétablissement ;
            # une erreur de transport plus récente ne l'établit pas.
            if page.get("status") == 200 and not page.get("error") and not page.get("external_redirect"):
                return None
            continue
        fetched = _date(page.get("fetched_at") or row["observed_at"])
        if fetched is not None and fetched < datetime.now(timezone.utc) - timedelta(hours=REFUSAL_HOURS):
            return None
        page["reused_observation_id"] = row["id"]
        page.setdefault("fetched_at", row["observed_at"])
        page["refresh_deferred"] = "Refus ou règle d'accès conservé pendant 48 heures"
        return page
    return None


def refresh_report(store, batch_id):
    """État sérialisable du lot, sans collecte, analyse ou écriture implicite."""
    batch = _refresh_batch(store, batch_id)
    qualification = qualification_report(store, batch_id)
    rows = {row["url"]: row for row in qualification["observations"]}
    sites = [{**selected, "observation": rows.get(selected["url"])}
             for selected in batch["config"]["refresh_selections"]]
    remaining = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND state IN ('pending','running')", (batch_id,))["n"]
    return {"parent_batch_id": batch["config"]["parent_batch_id"], "sites": sites,
            "provenance_batch_id": batch["config"]["provenance_batch_id"],
            "qualification": qualification["summary"], "pending_tasks": remaining,
            "resume_required": remaining > 0, "limits": {key: batch["config"][key] for key in REFRESH_LIMITS}}


def run_refresh(store, batch_id, collector=collect_page, progress=print, stop_after=None):
    """Reprendre une actualisation bornée ; aucune recherche ni relance API."""
    from .collection_schedule import checkpoint_limit, scheduled_collection
    _refresh_batch(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    stop_after = checkpoint_limit(stop_after)
    store.recover(batch_id)
    batch = _refresh_batch(store, batch_id)
    config = batch["config"]
    started = time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    processed, state, limit_reason = 0, "complete", None

    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise BudgetExceeded("Durée totale de l'actualisation atteinte")
        return value

    try:
        with store.transaction():
            store.db.execute("UPDATE batches SET active_started_at=?,state='running' WHERE id=?", (time.time(), batch_id))
        from .parallel_collection import public_concurrency, run_pending_pages
        parallel = public_concurrency(store) if collector is collect_page else 1
        # A front-check parent may also contain resource tasks. Preserve the
        # refresh policy's client-only scope rather than admitting those here.
        pool_safe = not store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' AND kind!='client' LIMIT 1", (batch_id,))
        if parallel > 1 and not pool_safe:
            parallel = 1
        use_pool = collector is collect_page and pool_safe and (parallel > 1 or scheduled_collection())
        if use_pool:
            def complete_page(task, page):
                record_page(store, task, page)
                with store.transaction():
                    store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?",
                                     (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))

            processed = run_pending_pages(store, batch, deadline=deadline, progress=progress,
                                          cached_page=lambda task: _recent_refusal(store, task["url"]),
                                          completed=complete_page, concurrency=parallel, stop_after=stop_after)
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
        while not use_pool:
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND kind='client' AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if not task:
                break
            remaining()
            page = _recent_refusal(store, task["url"])
            get_count = store.one("SELECT COUNT(*) AS n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and get_count >= config["max_gets"]:
                raise BudgetExceeded("Budget GET de l'actualisation atteint")
            if task["attempts"] >= 2:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?", (now(), task["id"]))
                continue
            with store.transaction():
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress("[%s] actualisation %s" % (batch_id, task["url"]))
            if page is None:
                page = collector(task["url"], seconds=min(config["task_seconds"], remaining()),
                                 max_requests=min(18, config["max_gets"] - get_count),
                                 before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]))
            record_page(store, task, page)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if stop_after is not None and processed >= stop_after:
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
    analyses = qualify_batch(store, batch_id)
    return {**store.summary(batch_id), "refresh": refresh_report(store, batch_id),
            "analyses_created": analyses["analyses_created"], "limit_reason": limit_reason}
