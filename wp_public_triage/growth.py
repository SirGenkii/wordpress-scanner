"""Approfondir les portfolios connus, sans nouvelle recherche ni nouveau budget API.

La politique de croissance ajoute des bornes au parcours partagé. Chaque visite
reste une tâche ordinaire, avec ses arêtes, son observation et sa qualification.
Les liens différés restent des preuves ; dépasser un quota ne les supprime pas.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .collection import collect_page, host_key, normalize_url
from .discovery import SELECTOR_VERSION as SOURCE_SELECTOR_VERSION, discovery_assessment
from .pipeline import _queue_links, extend_batch, run_batch, seed_agencies
from .qualification import qualification_report, qualify_batch
from .references import EXTRACTOR_VERSION, extract_page
from .storage import dumps, now, site_key


GROWTH_POLICY = "known-portfolios-1"
GROWTH_CACHE_HOURS = 168
ENTRY_POLICIES = {"inherited_agency_depth", "proven_reference_urls"}
COMPLETION_POLICIES = {"collect_backlog", "stop_at_client_quota"}
GROWTH_LIMITS = {
    "max_pages_per_agency": 50, "max_projects_per_agency": 30,
    "max_clients_per_agency": 40, "max_clients_per_batch": 40,
    "max_depth": 3, "max_gets": 500, "max_seconds": 900,
    "task_seconds": 30,
}
CLIENT_LIMIT_REASON = "Quota global de sites clients du lot atteint ; preuve conservée"
KNOWN_CLIENT_REASON = "Client déjà observé dans le corpus ; nouvelle preuve conservée sans revisite"
KNOWN_PAGE_REASON = "Fiche déjà observée ; liens inédits repris depuis son extraction conservée"
RESOURCE_PAGE_REASON = "Ressource statique ou profil d'équipe ; pas une fiche de réalisation à explorer"
TRACKING_PAGE_REASON = "Variante de suivi non visitée ; URL sans suivi déjà observée et réutilisable, preuves conservées"
EXCLUDED_SOURCE_REASON = "Source automatique de plateforme ou d’annuaire exclue ; preuves conservées sans nouvelle visite"
HUMAN_CONTEXT_REASON = "Revue humaine limitée à ses URL sources et clientes ; aucune exploration supplémentaire autorisée"
SOURCE_POLICY = "growth-source-context-1"
AGENCY_PAGE_KINDS = {"agency", "portfolio", "project", "qualification"}
_AGENCY_KINDS_SQL = "('agency','portfolio','project','qualification')"
_TRACKING_KEYS = {"gclid", "dclid", "fbclid", "msclkid", "gad_source", "gad_campaignid", "gbraid", "wbraid"}


def _growth_sources(store, batch_id):
    """Keep discovery context separate from an agency's CMS and human choices."""
    organizations = {row["site"]: row["id"] for row in store.rows("""SELECT o.id,s.identity_key site
        FROM organizations o JOIN sites s ON s.id=o.site_id ORDER BY o.id DESC""")}
    discoveries, sites = {}, set()
    for row in store.rows("SELECT id,batch_id,source,url,data_json FROM discoveries ORDER BY id"):
        try:
            key = site_key(normalize_url(row["url"]))
        except (ValueError, UnicodeError):
            continue
        row["data"] = json.loads(row.pop("data_json"))
        row["assessment"] = discovery_assessment(row["data"])
        discoveries.setdefault(key, []).append(row)
        if row["batch_id"] == batch_id:
            sites.add(key)
    sites.update(row["site"] for row in store.rows("""SELECT DISTINCT s.identity_key site FROM tasks t
        JOIN organizations o ON o.id=t.agency_id JOIN sites s ON s.id=o.site_id WHERE t.batch_id=?""", (batch_id,)))
    accepted = {}
    for row in store.rows("""SELECT r.agency_id,r.id relation_id,v.id review_id FROM relations r
        JOIN reviews v ON v.id=(SELECT MAX(id) FROM reviews WHERE relation_id=r.id)
        WHERE v.decision='accepted'"""):
        sources, clients = set(), set()
        for claim in store.rows("""SELECT c.data_json FROM claims c WHERE c.relation_id=?
            AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'""", (row["relation_id"],)):
            data = json.loads(claim["data_json"])
            for field, destination in (("source_url", sources), ("fetch_url", clients), ("url", clients)):
                try:
                    destination.add(normalize_url(data.get(field)))
                except (TypeError, ValueError, UnicodeError):
                    pass
        accepted.setdefault(row["agency_id"], []).append({"relation_id": row["relation_id"], "review_id": row["review_id"],
                                                          "source_urls": sorted(sources), "client_urls": sorted(clients)})
    result = []
    for site in sorted(sites):
        rows = sorted(discoveries.get(site, []), key=lambda row: (row["batch_id"] != batch_id, row["id"]))
        automatic = [row for row in rows if row["assessment"]["selection"] == "agency_candidate"]
        imports = [row for row in rows if row["source"] == "import"]
        human = accepted.get(organizations.get(site), [])
        selected = next(iter(automatic or imports or rows), None)
        mode = ("automatic_candidate" if automatic else "explicit_import" if imports
                else "human_accepted_relation" if human else "excluded_automatic_discoveries")
        result.append({"site": site, "agency_id": organizations.get(site), "eligible": bool(automatic or imports or human),
                       "automatic_eligible": bool(automatic), "basis": mode,
                       "human_accepted_relations": human, "selector_version": SOURCE_SELECTOR_VERSION,
                       "selected_discovery": selected,
                       "discoveries": [{"id": row["id"], "batch_id": row["batch_id"], "source": row["source"],
                                        "url": row["url"], "assessment": row["assessment"]} for row in rows]})
    return result


def _seed_growth_agencies(store, batch_id):
    seed_agencies(store, batch_id)
    config = store.batch(batch_id)["config"]
    for source in _growth_sources(store, batch_id):
        proof = source["selected_discovery"]
        if not source["eligible"] or proof is None:
            continue
        agency = source["agency_id"]
        human_urls = sorted({url for review in source["human_accepted_relations"] for url in review["source_urls"]
                             if site_key(url) == source["site"]})
        if source["basis"] == "human_accepted_relation" and not human_urls:
            continue
        entry = store.one("SELECT url FROM tasks WHERE batch_id=? AND agency_id=? AND kind='agency' ORDER BY id LIMIT 1", (batch_id, agency)) if agency else None
        count = store.one("SELECT COUNT(DISTINCT agency_id) n FROM tasks WHERE batch_id=? AND kind='agency'", (batch_id,))["n"]
        if not entry and count >= config["max_agencies"]:
            continue
        agency = agency or store.agency(proof["url"], proof["data"].get("title"))
        entry_url = (human_urls[0] if source["basis"] == "human_accepted_relation" else normalize_url(proof["url"]))
        store.enqueue(batch_id, agency, entry["url"] if entry else entry_url, "agency", priority=0,
                      discovery_id=proof["id"], evidence={"kind": "growth_source_context", "policy": SOURCE_POLICY,
                      "basis": source["basis"], "automatic_selection": proof["assessment"],
                      "source_batch_id": proof["batch_id"], "human_accepted_relations": source["human_accepted_relations"]})


def _guard_growth_sources(store, batch_id):
    sources = _growth_sources(store, batch_id)
    allowed = {source["agency_id"]: source for source in sources if source["eligible"] and source["agency_id"] is not None}
    for task in store.rows("""SELECT t.id,t.agency_id,t.url FROM tasks t WHERE t.batch_id=? AND t.state='pending'
        AND NOT EXISTS(SELECT 1 FROM observations o WHERE o.task_id=t.id)""", (batch_id,)):
        source = allowed.get(task["agency_id"])
        human_urls = ({url for review in source["human_accepted_relations"] for field in ("source_urls", "client_urls")
                       for url in review[field]} if source and source["basis"] == "human_accepted_relation" else None)
        reason = (EXCLUDED_SOURCE_REASON if source is None else HUMAN_CONTEXT_REASON
                  if human_urls is not None and task["url"] not in human_urls else None)
        if reason:
            store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?",
                             (reason, now(), task["id"]))
    return allowed


def _wordpress_link(link, url):
    # Only the link's project wording/path influences priority, never the
    # agency's CMS or its hostname. Client CMS qualification stays separate.
    path = urlsplit(url).path
    # Some catalogues stamp every card WORDPRESS even on a /prestashop/ case.
    # Keep conflicting references eligible, without giving them WP priority.
    if re.search(r"/(?:prestashop|drupal|magento)(?:/|$)", path, re.I):
        return False
    return bool(re.search(r"wordpress|woocommerce", " ".join((path,
                      link.get("anchor", ""), link.get("context", ""))), re.I))


def _resource_page(url):
    path = urlsplit(url).path.lower()
    return bool(re.search(r"\.(?:jpe?g|png|gif|webp|svg|pdf|zip|mp4|css|js)$", path)
                or re.search(r"^/(?:equipage|equipe|team)(?:/|$)", path))


def latest_growth(store, parent_batch_id):
    """Retrouver le dernier lot explicite du parent, même terminé ou interrompu."""
    store.batch(parent_batch_id)
    for row in store.rows("SELECT id,config_json FROM batches WHERE source='extension' ORDER BY rowid DESC"):
        config = json.loads(row["config_json"])
        if config.get("growth_policy") == GROWTH_POLICY and config.get("parent_batch_id") == parent_batch_id:
            return row["id"]
    return None


def _validate_growth(store, batch_id):
    batch = store.batch(batch_id)
    config = batch["config"]
    if batch["source"] != "extension" or config.get("growth_policy") != GROWTH_POLICY:
        raise ValueError("Ce lot n'est pas une exploration de croissance")
    for name, maximum in GROWTH_LIMITS.items():
        value = config.get(name)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("%s doit être un entier entre 1 et %s" % (name, maximum))
    if config.get("cache_max_age_hours") != GROWTH_CACHE_HOURS:
        raise ValueError("La croissance conserve les refus et observations pendant 7 jours sans les redater")
    entry_policy = config.get("entry_policy", "inherited_agency_depth")
    if not isinstance(entry_policy, str) or entry_policy not in ENTRY_POLICIES:
        raise ValueError("Politique d'entrée du lot inconnue")
    completion = config.get("completion_policy", "collect_backlog")
    if not isinstance(completion, str) or completion not in COMPLETION_POLICIES:
        raise ValueError("Politique de fin du lot inconnue")
    return batch


def _current_extraction(row, city):
    """Réutiliser une extraction actuelle ou relire seulement un brut non expiré."""
    if row.get("kind") not in AGENCY_PAGE_KINDS:
        return None
    page = json.loads(row["page_json"])
    extraction = json.loads(row["extraction_json"])
    if (page.get("status") != 200 or page.get("error") or page.get("external_redirect")
            or page.get("compressed") or page.get("truncated")):
        return None
    if extraction.get("extractor_version") != EXTRACTOR_VERSION:
        try:
            expiration = datetime.fromisoformat(row["raw_expires_at"])
        except (TypeError, ValueError):
            return None
        if (not expiration.tzinfo or expiration <= datetime.now(timezone.utc)
                or page.get("raw_expired") or "text" not in page):
            return None
        role = row["kind"] if row["kind"] in {"agency", "portfolio", "project"} else "agency"
        extraction = extract_page(page.get("final_url") or row["url"], page["text"], city=city, role=role)
    if extraction.get("coverage", {}).get("limits_reached") or extraction.get("coverage", {}).get("challenge"):
        return None
    return extraction


def _tracking_covered_source(store, agency_id, url):
    """Omit a tracking-only variant, without declaring URL equivalence or success.

    This local queue choice does not normalise URL identities. Functional query
    parameters, a failed/expired source, or another host never justify omission.
    The exact published href remains in its task edge and source extraction.
    """
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    if not query or any(not (key.lower().startswith("utm_") or key.lower() in _TRACKING_KEYS) for key, _ in query):
        return None
    without_tracking = urlunsplit(parsed._replace(query=""))
    row = store.one("""SELECT o.*,t.url,t.kind,t.state,b.city FROM observations o
        JOIN tasks t ON t.id=o.task_id JOIN batches b ON b.id=t.batch_id WHERE t.agency_id=? AND t.url=?
        AND t.kind IN """ + _AGENCY_KINDS_SQL + " ORDER BY o.id DESC LIMIT 1", (agency_id, without_tracking))
    if not row or row["state"] != "done":
        return None
    page = json.loads(row["page_json"])
    try:
        fetched = datetime.fromisoformat(page.get("fetched_at") or row["observed_at"])
        expiration = datetime.fromisoformat(row["raw_expires_at"])
    except (ValueError, TypeError):
        return None
    current = datetime.now(timezone.utc)
    if (not fetched.tzinfo or not expiration.tzinfo or fetched > current or expiration <= current
            or (current - fetched).total_seconds() > GROWTH_CACHE_HOURS * 3600
            or page.get("profile") != "direct" or page.get("raw_expired")):
        return None
    if _current_extraction(row, row["city"]) is None:
        return None
    return {"observation_id": row["id"], "url": row["url"], "observed_at": row["observed_at"],
            "sha256": page.get("sha256"), "policy": "tracking_variant_omitted"}


def _seed_known_projects(store, batch_id):
    """Enfiler d'abord les fiches jamais observées, depuis les preuves de tous les lots.

    L'arête pointe sur la vraie tâche et observation d'origine, sans inventer une
    visite de page intermédiaire dans le nouveau lot. Le collecteur partagé prend
    ensuite en charge robots, refus, TLS, redirections et budgets.
    """
    config = store.batch(batch_id)["config"]
    direct_entries = config.get("entry_policy") == "proven_reference_urls"
    agencies = store.rows("SELECT DISTINCT agency_id FROM tasks WHERE batch_id=? AND kind='agency'", (batch_id,))
    allowed = {source["agency_id"] for source in _growth_sources(store, batch_id)
               if source["eligible"] and source["basis"] != "human_accepted_relation"}
    added = 0
    for agency in agencies:
        if agency["agency_id"] not in allowed:
            continue
        seen_sources = set()
        candidates = []
        for row in store.rows("""SELECT o.*,t.id AS source_task_id,t.agency_id,t.kind,t.depth,t.url,t.batch_id
            FROM observations o JOIN tasks t ON t.id=o.task_id
            WHERE t.agency_id=? AND t.kind IN ('agency','portfolio','project','qualification') AND t.state='done'
            ORDER BY o.id DESC""", (agency["agency_id"],)):
            if row["url"] in seen_sources:
                continue
            seen_sources.add(row["url"])
            if row["depth"] >= config["max_depth"] and not direct_entries:
                continue
            extraction = _current_extraction(row, config["city"])
            if extraction is None:
                continue
            # deferred_links duplicates some internal_links; enqueue's stable
            # fingerprint keeps the original edge only once.
            links = extraction.get("internal_links", []) + extraction.get("deferred_links", [])
            seen_links = set()
            for link in links:
                if link.get("role") not in {"portfolio", "project"}:
                    continue
                if row["depth"] >= config["max_depth"] and link["role"] != "project":
                    continue
                try:
                    url = normalize_url(link.get("fetch_url") or link["url"])
                except (KeyError, ValueError, UnicodeError):
                    continue
                if url in seen_links or host_key(url) != host_key(row["url"]) or url == row["url"]:
                    continue
                if _resource_page(url):
                    continue
                seen_links.add(url)
                if store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.url=? LIMIT 1", (url,)):
                    continue
                candidates.append((row, link, url))
        # Actual project routes get their opportunity before additional indexes.
        candidates.sort(key=lambda entry: (not _wordpress_link(entry[1], entry[2]),
                         entry[1]["role"] != "project", entry[0]["id"], entry[2]))
        for row, link, url in candidates:
            role = link["role"]
            existing = store.one("SELECT id FROM tasks WHERE batch_id=? AND agency_id=? AND url=? AND kind!='client'",
                                 (batch_id, agency["agency_id"], url))
            count = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND agency_id=? AND kind!='client' AND state!='skipped'",
                              (batch_id, agency["agency_id"]))["n"]
            role_count = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND agency_id=? AND kind=? AND state!='skipped'",
                                   (batch_id, agency["agency_id"], role))["n"]
            role_limit = config["max_projects_per_agency"] if role == "project" else 2
            if not existing and (count >= config["max_pages_per_agency"] or role_count >= role_limit):
                continue
            depth = 0 if direct_entries and role == "project" else row["depth"] + 1
            store.enqueue(batch_id, agency["agency_id"], url, role, depth=depth,
                          priority=-3 if _wordpress_link(link, url) else -1, parent_task_id=row["source_task_id"],
                          evidence={**{key: value for key, value in link.items() if key != "reason"},
                                    "observation_id": row["id"], "source_batch_id": row["batch_id"],
                                    "source_observation_id": row["id"], "source_depth": row["depth"],
                                    "source_observed_at": row["observed_at"], "growth_policy": GROWTH_POLICY})
            added += int(not existing and role == "project")
    return added


def create_growth(store, parent_batch_id, entry_policy="inherited_agency_depth", completion_policy="collect_backlog", client_quota=40):
    """Créer un nouveau lot explicite ; la reprise utilise son même identifiant.

    La CLI peut appeler latest_growth avant cette fonction pour éviter d'allouer
    de nouveaux quotas à chaque relance. Les découvertes et le registre financier
    sont ceux du socle existant ; aucun fournisseur n'est construit ici.
    """
    if not isinstance(entry_policy, str) or entry_policy not in ENTRY_POLICIES:
        raise ValueError("Politique d'entrée du lot inconnue")
    if not isinstance(completion_policy, str) or completion_policy not in COMPLETION_POLICIES:
        raise ValueError("Politique de fin du lot inconnue")
    if type(client_quota) is not int or not 1 <= client_quota <= GROWTH_LIMITS["max_clients_per_batch"]:
        raise ValueError("Le quota de clients doit être un entier entre 1 et 40")
    with store.transaction():
        baseline = [row["identity_key"] for row in store.rows("SELECT identity_key FROM sites ORDER BY id")]
        old_clients = sorted({site_key(row["url"]) for row in store.rows("SELECT DISTINCT t.url FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.kind='client'")})
        old_pages = [row["url"] for row in store.rows("SELECT DISTINCT t.url FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.kind IN ('project','qualification')")]
        batch_id = extend_batch(store, parent_batch_id)
        config = {**store.batch(batch_id)["config"], **GROWTH_LIMITS,
                  "growth_policy": GROWTH_POLICY, "growth_mode": "known_references_first",
                  "growth_source_policy": SOURCE_POLICY,
                  "growth_baseline_sites": baseline, "cache_max_age_hours": GROWTH_CACHE_HOURS,
                  "growth_skip_observed_clients": True, "growth_baseline_client_sites": old_clients,
                  "growth_baseline_reference_urls": old_pages}
        config.update(entry_policy=entry_policy, completion_policy=completion_policy,
                      max_clients_per_batch=client_quota,
                      depth_origin="proven_reference_url" if entry_policy == "proven_reference_urls" else "agency_entry")
        config.pop("growth_limit_reason", None)
        config.pop("entry_policy_reason", None)
        if entry_policy == "proven_reference_urls":
            config["entry_policy_reason"] = "Nouveau lot explicite depuis des URL de fiches déjà prouvées : profondeur 0 à l'entrée, sources historiques conservées sans inventer de visite intermédiaire."
        store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch_id))
        _validate_growth(store, batch_id)
        _seed_growth_agencies(store, batch_id)
        seeded = _seed_known_projects(store, batch_id)
        config["growth_seeded_projects"] = seeded
        human_scopes = {source["agency_id"]: {review["relation_id"] for review in source["human_accepted_relations"]}
                        for source in _growth_sources(store, batch_id) if source["basis"] == "human_accepted_relation"}
        backlog = set()
        for row in store.rows("""SELECT c.data_json,c.relation_id,o.id AS observation_id,o.observed_at,t.id AS origin_task_id,t.batch_id,t.agency_id
            FROM claims c JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id
            WHERE t.agency_id IN (SELECT agency_id FROM tasks WHERE batch_id=? AND kind='agency')
              AND COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'
            ORDER BY c.id""", (batch_id,)):
            if row["agency_id"] in human_scopes and row["relation_id"] not in human_scopes[row["agency_id"]]:
                continue
            ref = json.loads(row["data_json"])
            if ref.get("state") != "candidate" or not ref.get("url") or ref.get("partial_source"):
                continue
            try:
                target = normalize_url(ref.get("fetch_url") or ref["url"])
            except (ValueError, UnicodeError):
                continue
            key = site_key(target)
            if key in old_clients or (key not in backlog and len(backlog) >= config["max_clients_per_batch"]):
                continue
            backlog.add(key)
            store.enqueue(batch_id, row["agency_id"], target, "client", priority=-4,
                          parent_task_id=row["origin_task_id"], evidence={**ref,
                          "observation_id": row["observation_id"], "source_batch_id": row["batch_id"],
                          "source_observed_at": row["observed_at"], "growth_backlog": True})
        config["growth_backlog_sites"] = sorted(backlog)
        store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch_id))
    return batch_id


def _stop_at_client_quota(store, batch_id):
    """Stop this explicit collection policy without discarding pending work."""
    config = store.batch(batch_id)["config"]
    if config.get("completion_policy", "collect_backlog") != "stop_at_client_quota":
        return False
    observed = {site_key(row["url"]) for row in store.rows("""SELECT t.url FROM tasks t
        JOIN observations o ON o.task_id=t.id WHERE t.batch_id=? AND t.kind='client'""", (batch_id,))}
    if len(observed) < config["max_clients_per_batch"]:
        return False
    pending = store.one("SELECT id FROM tasks WHERE batch_id=? AND state IN ('pending','running') LIMIT 1", (batch_id,))
    with store.transaction():
        if pending:
            config["growth_limit_reason"] = "Quota de %s identités clientes observées atteint ; tâches restantes conservées, nouveau lot explicite nécessaire pour un nouveau quota." % config["max_clients_per_batch"]
        else:
            config.pop("growth_limit_reason", None)
        store.db.execute("UPDATE batches SET state=?,config_json=? WHERE id=?",
                         ("limited" if pending else "complete", dumps(config), batch_id))
    return True


def _limit_clients(store, batch_id):
    """Limiter les sites admis, sans effacer de référence ni de décision humaine.

    Plusieurs URL ou agences du même site gardent leurs preuves et leur visite.
    Les observations existantes passent avant les tâches en attente après reprise.
    """
    maximum = store.batch(batch_id)["config"]["max_clients_per_batch"]
    config = store.batch(batch_id)["config"]
    known = set(config.get("growth_baseline_client_sites", [])) if config.get("growth_skip_observed_clients") else set()
    admitted = set()
    with store.transaction():
        rows = store.rows("""SELECT t.*,o.id AS observation_id FROM tasks t
            LEFT JOIN observations o ON o.task_id=t.id
            WHERE t.batch_id=? AND t.kind='client' AND t.state!='skipped'
            ORDER BY (o.id IS NULL),t.id""", (batch_id,))
        for row in rows:
            key = site_key(row["url"])
            if key in known and row["observation_id"] is None:
                store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?",
                                 (KNOWN_CLIENT_REASON, now(), row["id"]))
                continue
            if key not in admitted and len(admitted) >= maximum and row["observation_id"] is None:
                store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?",
                                 (CLIENT_LIMIT_REASON, now(), row["id"]))
            else:
                admitted.add(key)
                if row["state"] == "pending":
                    # Complete the new reference → client path immediately.
                    store.db.execute("UPDATE tasks SET priority=-4 WHERE id=?", (row["id"],))


def _prepare_queue(store, batch_id, after_observation=0):
    """Free known-page slots and backfill useful links before the next visit.

    The shared recorder preserves all claims even when its per-agency queue is
    full. Replay only eligible links after pruning, so old clients/projects do
    not hide new targets later in the same portfolio. The original extraction
    and its exact links remain untouched.
    """
    config = store.batch(batch_id)["config"]
    with store.transaction():
        allowed = _guard_growth_sources(store, batch_id)
    if not config.get("growth_skip_observed_clients"):
        _limit_clients(store, batch_id)
        return
    known_pages = set(config.get("growth_baseline_reference_urls", []))
    known_clients = set(config["growth_baseline_client_sites"])
    with store.transaction():
        for task in store.rows("SELECT * FROM tasks WHERE batch_id=? AND state='pending' AND kind IN " + _AGENCY_KINDS_SQL, (batch_id,)):
            reason = RESOURCE_PAGE_REASON if _resource_page(task["url"]) else KNOWN_PAGE_REASON if task["kind"] in {"project", "qualification"} and task["url"] in known_pages else None
            tracking_source = _tracking_covered_source(store, task["agency_id"], task["url"]) if reason is None else None
            if tracking_source:
                reason = TRACKING_PAGE_REASON
                store.enqueue(batch_id, task["agency_id"], task["url"], task["kind"], task["depth"], task["priority"],
                              parent_task_id=None, evidence={"kind": "tracking_variant_omitted", "covered_source": tracking_source})
            if reason:
                store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?", (reason, now(), task["id"]))
        _limit_clients(store, batch_id)
        for row in store.rows("""SELECT t.*,o.id AS observation_id,o.page_json,o.extraction_json
            FROM tasks t JOIN observations o ON o.task_id=t.id
            WHERE t.batch_id=? AND t.kind IN ('agency','portfolio','project','qualification') AND t.state='done' AND o.id>? ORDER BY o.id""", (batch_id, after_observation)):
            if row["agency_id"] not in allowed:
                continue
            if allowed[row["agency_id"]]["basis"] == "human_accepted_relation":
                continue
            extraction = json.loads(row["extraction_json"])
            links = []
            for link in extraction.get("internal_links", []):
                try:
                    url = normalize_url(link.get("fetch_url") or link["url"])
                except (KeyError, ValueError, UnicodeError):
                    continue
                if _resource_page(url) or (link["role"] in {"project", "qualification"} and url in known_pages):
                    continue
                links.append(link)
            _queue_links(store, row, {**extraction, "internal_links": links}, row["observation_id"])
            page = json.loads(row["page_json"])
            for ref in extraction.get("references", []):
                if ref.get("state") != "candidate" or not ref.get("url"):
                    continue
                try:
                    target = normalize_url(ref.get("fetch_url") or ref["url"])
                except (ValueError, UnicodeError):
                    continue
                if site_key(target) in known_clients:
                    continue
                count = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND agency_id=? AND kind='client' AND state!='skipped'", (batch_id, row["agency_id"]))["n"]
                if count >= config["max_clients_per_agency"]:
                    continue
                store.enqueue(batch_id, row["agency_id"], target, "client", priority=-4,
                              parent_task_id=row["id"], evidence={**ref, "source_url": page["final_url"],
                              "source_observed_at": page.get("fetched_at"), "partial_source": False,
                              "extractor_version": extraction.get("extractor_version", "unknown"),
                              "observation_id": row["observation_id"]})
        for task in store.rows("SELECT * FROM tasks WHERE batch_id=? AND state='pending' AND kind IN ('project','portfolio')", (batch_id,)):
            wordpress = any(_wordpress_link(json.loads(edge["evidence_json"]), task["url"])
                            for edge in store.rows("SELECT evidence_json FROM task_edges WHERE task_id=?", (task["id"],)))
            store.db.execute("UPDATE tasks SET priority=? WHERE id=?", (-3 if wordpress else -1, task["id"]))
        _limit_clients(store, batch_id)


def growth_report(store, batch_id):
    """Mesurer les candidats et observations, sans assimiler une offre au CMS."""
    config = _validate_growth(store, batch_id)["config"]
    baseline = set(config["growth_baseline_sites"])
    candidates = set(config.get("growth_backlog_sites", []))
    for row in store.rows("""SELECT s.identity_key,c.data_json FROM claims c
        JOIN relations r ON r.id=c.relation_id JOIN sites s ON s.id=r.site_id
        JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id
        WHERE t.batch_id=? AND COALESCE((SELECT state FROM claim_assessments
            WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active')='active'""", (batch_id,)):
        if json.loads(row["data_json"]).get("state") == "candidate":
            candidates.add(row["identity_key"])
    qualification = qualification_report(store, batch_id)
    observed, detected, probable = set(), set(), set()
    cms_by_site = {}
    # A site can have several current URL observations. Conflicting detected CMS
    # remain ambiguous rather than inflating the WordPress total.
    for row in qualification["observations"]:
        key = row["site"]
        if row["observation_id"] is not None:
            observed.add(key)
        cms = (row.get("result") or {}).get("cms", {})
        cms_by_site.setdefault(key, []).append(cms)
    for key, results in cms_by_site.items():
        detected_names = {cms.get("name") for cms in results if cms.get("state") == "detected"}
        ambiguous = any(cms.get("state") == "ambiguous" for cms in results)
        if not ambiguous and detected_names == {"WordPress"}:
            detected.add(key)
        elif not ambiguous and not detected_names and any(cms.get("name") == "WordPress" and cms.get("state") == "probable" for cms in results):
            probable.add(key)
    skipped = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND kind='client' AND state='skipped' AND error=?",
                        (batch_id, CLIENT_LIMIT_REASON))["n"]
    reused = store.one("SELECT COUNT(*) AS n FROM tasks WHERE batch_id=? AND kind='client' AND state='skipped' AND error=?", (batch_id, KNOWN_CLIENT_REASON))["n"]
    return {"policy": GROWTH_POLICY, "network_searches": 0,
            "source_policy": SOURCE_POLICY,
            "source_selection": [{key: value for key, value in source.items() if key != "selected_discovery"}
                                 for source in _growth_sources(store, batch_id)],
            "completion_policy": config.get("completion_policy", "collect_backlog"),
            "limit_reason": config.get("growth_limit_reason"),
            "seeded_known_projects": config.get("growth_seeded_projects", 0),
            "candidate_sites": len(candidates), "known_candidate_sites": len(candidates & baseline),
            "new_candidate_sites": len(candidates - baseline),
            "observed_client_sites": len(observed), "new_observed_client_sites": len(observed - baseline),
            "newly_observed_client_sites": len(observed - set(config.get("growth_baseline_client_sites", []))),
            "wordpress_detected_sites": len(detected), "wordpress_probable_sites": len(probable),
            "new_wordpress_detected_sites": len(detected - baseline),
            "new_wordpress_probable_sites": len(probable - baseline),
            "client_tasks_deferred_by_limit": skipped,
            "known_client_tasks_not_revisited": reused,
            "limits": {name: config[name] for name in GROWTH_LIMITS}}


def run_growth(store, batch_id, collector=collect_page, progress=print, stop_after=None):
    """Exécuter/reprendre le lot borné et qualifier le cache à chaque checkpoint.

    Le checkpoint d'une seule observation permet d'appliquer le plafond global
    de sites avant toute prochaine visite. Le pipeline reste responsable du
    compteur GET persistant et du temps actif cumulé, y compris après un arrêt.
    """
    _validate_growth(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    from .collection_schedule import checkpoint_limit
    stop_after = checkpoint_limit(stop_after)
    store.recover(batch_id)
    quota_stopped = _stop_at_client_quota(store, batch_id)
    if not quota_stopped:
        _prepare_queue(store, batch_id)
    processed = 0
    while not quota_stopped:
        _limit_clients(store, batch_id)
        before = store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch_id,))["n"]
        last_observation = store.one("SELECT COALESCE(MAX(o.id),0) AS id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch_id,))["id"]
        summary = run_batch(store, batch_id, collector=collector, progress=progress, stop_after=1)
        _prepare_queue(store, batch_id, last_observation)
        after = store.one("SELECT COUNT(*) AS n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch_id,))["n"]
        processed += after - before
        if _stop_at_client_quota(store, batch_id):
            break
        if (summary["batch"]["state"] != "paused"
                or (stop_after is not None and processed >= stop_after)):
            break
    qualify_batch(store, batch_id)
    from .front import analyze_front_batch
    front_run = analyze_front_batch(store, batch_id)
    summary = store.summary(batch_id)
    summary["growth"] = growth_report(store, batch_id)
    summary["limit_reason"] = summary["growth"]["limit_reason"]
    summary["front_run"] = front_run
    return summary
