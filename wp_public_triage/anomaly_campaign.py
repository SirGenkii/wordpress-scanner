"""Explicit, resumable campaigns of bounded checks and strict anomaly counting.

Campaigns are manifests in metadata. Their child path_check batches retain their
own existing GET/time quotas; resuming never allocates replacement child batches.
The target count is an evidence view, never a detector or a prospect score.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import uuid
from urllib.parse import urlsplit

from .collection import collect_page
from .browsing import browser_report
from .corpus import corpus_snapshot
from .front import front_report
from .link_policy import (all_publication_proofs_are_helpers, is_technical_helper_proof,
                          read_link_policy_assessments)
from .paths import (DEFAULT_PAGES_PER_SITE, MAX_PAGES_PER_SITE, create_path_check,
                    is_utility_url, path_report, run_path_check)
from .storage import dumps, now, site_key


VERSION = "anomaly-campaign-1"
PREFIX = "anomaly_campaign:"
MAX_SITES = 100
DETECTED_STATES = {"current_detected", "historical_detected", "path_detected", "alias_historical_detected"}


def _date(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _clock(value=None):
    value = value or datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Une date avec fuseau est requise")
    return value


def _groups(store, sites):
    """Merge only proven permanent root aliases on the same www/bare host."""
    by_key = {site["site"]: site["site_id"] for site in sites}
    roots = {site_id: site_id for site_id in by_key.values()}

    def root(site_id):
        while roots[site_id] != site_id:
            roots[site_id] = roots[roots[site_id]]
            site_id = roots[site_id]
        return site_id

    for row in store.rows("SELECT url,destination,status FROM aliases WHERE status IN (301,308) ORDER BY id"):
        try:
            source, destination = urlsplit(row["url"]), urlsplit(row["destination"])
            if (source.path not in {"", "/"} or destination.path not in {"", "/"}
                    or source.query or destination.query
                    or (source.hostname or "").removeprefix("www.") != (destination.hostname or "").removeprefix("www.")):
                continue
            left, right = by_key.get(site_key(row["url"])), by_key.get(site_key(row["destination"]))
            if left is not None and right is not None:
                a, b = root(left), root(right)
                roots[max(a, b)] = min(a, b)
        except (ValueError, UnicodeError):
            continue
    return {site_id: root(site_id) for site_id in roots}


def _wordpress(site):
    """Keep the exact dated CMS proof, rather than inferring CMS from a failure."""
    proofs, other_cms_proofs = [], []
    for observation in site.get("technical_observations", []):
        analyses = [observation.get("result") or {}]
        analyses.extend(row.get("result") or {} for row in observation.get("history", []))
        for analysis in analyses:
            cms = analysis.get("cms", {})
            if (cms.get("state") == "detected" and cms.get("name") not in {None, "WordPress"}
                    and cms.get("evidence") and _date(observation.get("observed_at"))):
                other_cms_proofs.append({"name": cms["name"], "observed_at": observation["observed_at"],
                                         "observation_id": observation["observation_id"]})
            if (cms.get("name") == "WordPress" and cms.get("state") in {"detected", "probable"}
                    and cms.get("evidence") and _date(observation.get("observed_at"))):
                proof = {"observation_id": observation["observation_id"],
                         "observed_at": observation["observed_at"], "url": observation["url"],
                         "state": cms["state"], "evidence": cms["evidence"],
                         "analyzer_version": analysis.get("analyzer_version")}
                if proof not in proofs:
                    proofs.append(proof)
    detected = [proof for proof in proofs if proof["state"] == "detected"]
    current_cms = site.get("cms", {})
    latest_wp = max(detected, key=lambda proof: (_date(proof["observed_at"]), proof["observation_id"])) if detected else None
    latest_other = max(other_cms_proofs, key=lambda proof: (_date(proof["observed_at"]), proof["observation_id"])) if other_cms_proofs else None
    migrated = latest_other is not None and (latest_wp is None or (_date(latest_other["observed_at"]), latest_other["observation_id"]) > (_date(latest_wp["observed_at"]), latest_wp["observation_id"]))
    if migrated or (current_cms.get("state") == "detected" and current_cms.get("name") not in {None, "WordPress"}):
        return {"state": "currently_other_cms", "proof": max(detected, key=lambda proof: _date(proof["observed_at"])) if detected else None,
                "current_cms": latest_other["name"] if migrated else current_cms.get("name"), "other_cms_proof": latest_other}
    if detected:
        latest = max(detected, key=lambda proof: (_date(proof["observed_at"]), proof["observation_id"]))
        current = site.get("cms", {}).get("name") == "WordPress" and site["cms"].get("state") == "detected"
        return {"state": "current_detected" if current else "historical_detected", "proof": latest}
    if proofs:
        return {"state": "probable", "proof": max(proofs, key=lambda proof: _date(proof["observed_at"]))}
    return {"state": "not_proved", "proof": None}


def _fresh(value, clock, hours):
    date = _date(value)
    return date is not None and clock - timedelta(hours=hours) <= date <= clock


def wordpress_anomaly_report(store, *, max_age_hours=48, as_of=None):
    """Read evidence-backed WordPress anomalies, excluding stale reference 404s.

    Latest observed HTML/path response wins for an exact URL. Refusals and
    transport failures remain unknown; no old alert is borrowed through them.
    Probable-only WordPress is returned separately, outside the requested count.
    """
    if type(max_age_hours) is not int or not 1 <= max_age_hours <= 168:
        raise ValueError("Fraîcheur entre 1 et 168 heures requise")
    clock = _clock(as_of)
    # Keep the existing recent-only helper policy for the active report. Also
    # read the stored classifications for old observations when evaluating the
    # aggregate historical count. This does not prepare new classifications.
    oldest = store.one("SELECT MIN(observed_at) oldest FROM observations")
    oldest_date = _date(oldest["oldest"]) if oldest else None
    history_hours = (max(max_age_hours, int((clock - oldest_date).total_seconds() // 3600) + 1)
                     if oldest_date is not None else max_age_hours)
    historical_helpers = read_link_policy_assessments(store, as_of=clock, max_age_hours=history_hours)
    helper_assessments = {key: assessment for key, assessment in historical_helpers.items()
                          if _fresh(assessment.get("facts", {}).get("source_observed_at"), clock, max_age_hours)}
    corpus = corpus_snapshot(store)
    from .source_triage import is_root_url, source_triage_report
    sources = source_triage_report(store, max_age_hours=max_age_hours, as_of=clock, include_observations=True)
    active = [site for site in corpus["sites"] if site["reference_state"] == "candidate"
              and site.get("human_decision") != "rejected"]
    client_ids = {site['site_id'] for site in active}
    agency_ids = {site['site_id'] for site in sources['known_sites']}
    combined = {site['site_id']: site for site in active}
    for site in sources['known_sites']:
        existing = combined.get(site['site_id'])
        combined[site['site_id']] = ({**existing, 'technical_observations':
            existing.get('technical_observations', []) + site.get('technical_observations', [])}
            if existing else site)
    # An agency channel must not reintroduce a human-excluded client identity,
    # including through the same permanent root alias used by the goal count.
    rejected = [site for site in corpus['sites'] if site.get('human_decision') == 'rejected']
    exclusion_groups = _groups(store, list({**combined, **{s['site_id']: s for s in rejected}}.values()))
    blocked_groups = {exclusion_groups[s['site_id']] for s in rejected}
    active = [site for site in combined.values() if exclusion_groups[site['site_id']] not in blocked_groups]
    by_id = {site["site_id"]: site for site in active}
    by_key = {site["site"]: site["site_id"] for site in active}
    groups = _groups(store, active)
    wordpress = {site_id: _wordpress(site) for site_id, site in by_id.items()}
    current_technical = {observation["observation_id"]: observation.get("result")
                         for site in active for observation in site.get("technical_observations", [])
                         if observation.get("observation_id") is not None and observation.get("result")}
    latest = {}
    checked = set()
    ever_checked = set()
    publications = {}
    source_pages = {}

    def add(site_id, url, date, observation_id, front, channel, edges=None, technical=None):
        if site_id not in by_id or _date(date) is None:
            return
        # A path observation can add direct CMS evidence without rewriting the
        # displayed client CMS. Its proof remains explicitly from that page.
        cms = (technical or {}).get("cms", {})
        if (cms.get("name") == "WordPress" and cms.get("state") == "detected" and cms.get("evidence")
                and wordpress[site_id]["state"] in {"not_proved", "probable"}):
            wordpress[site_id] = {"state": "path_detected", "proof": {"observation_id": observation_id,
                                 "observed_at": date, "url": url, "state": "detected", "evidence": cms["evidence"]}}
        row = {"site_id": site_id, "url": url, "observed_at": date, "observation_id": observation_id,
               "channel": channel, "front": front or {}, "link_proofs": edges or []}
        coherent_technical = current_technical.get(observation_id) if channel == "client_html" else technical
        if (coherent_technical or {}).get("public_state", {}).get("state") in {"blocked", "collection_error"}:
            row["front"] = {"findings": [], "triage": {"state": "unknown", "reasons": ["current_collection_state_not_observable"]}}
        if edges:
            publications.setdefault((site_id, url), []).extend(edges)
        previous = latest.get((site_id, url))
        if previous is not None and _date(date) == _date(previous["observed_at"]):
            # Browser IDs belong to another table: their numeric order cannot
            # establish which response happened later within the same second.
            conflict = previous.get("simultaneous_observations")
            separate_tables = (channel == "browser") != (previous["channel"] == "browser")
            contradictory = row["front"].get("triage", {}).get("state", "unknown") != previous["front"].get("triage", {}).get("state", "unknown")
            if conflict or (separate_tables and contradictory):
                observations = conflict or [{key: previous[key] for key in ("channel", "observation_id", "observed_at")}]
                observations.append({key: row[key] for key in ("channel", "observation_id", "observed_at")})
                latest[(site_id, url)] = {**row, "observation_id": None, "channel": "simultaneous_channels",
                    "front": {"findings": [], "triage": {"state": "unknown", "reasons": ["conflicting_channels_at_same_time"]}},
                    "simultaneous_observations": observations}
                return
        if previous is None or (_date(date), observation_id or 0) > (_date(previous["observed_at"]), previous["observation_id"] or 0):
            latest[(site_id, url)] = row

    for row in front_report(store)["observations"]:
        site_id = by_key.get(row["site"])
        if row["observation_id"] is not None:
            combined = {**(row.get("result") or {}), "findings": row["findings"], "triage": row["triage"]}
            add(site_id, row["url"], row["observed_at"], row["observation_id"], combined, "client_html")

    for batch in store.rows("SELECT id,config_json FROM batches WHERE source='path_check' ORDER BY rowid"):
        report = path_report(store, batch["id"])
        for page in report["pages"]:
            date = _date(page.get("observed_at"))
            if page["observation_id"] is not None and date is not None and date <= clock:
                ever_checked.add(page["site_id"])
            if _fresh(page.get("observed_at"), clock, max_age_hours):
                checked.add(page["site_id"])
            add(page["site_id"], page["url"], page.get("observed_at"), page["observation_id"],
                page["result"].get("front"), "path_check", page["edges"], page["result"].get("technical"))

    for row in browser_report(store)["observations"]:
        if row["observation_id"] is not None:
            analysis = row.get("result") or {}
            add(by_key.get(row["site"]), row["url"], row["observed_at"], row["observation_id"], analysis, "browser")

    for row in sources['observations']:
        edges = [{'evidence': {'kind': 'published_internal_link', **link}}
                 for link in row['link_proofs']]
        front = row['front']
        if row['site_id'] not in client_ids and not edges and not is_root_url(row['url']):
            # Source-only discoveries retain the stricter requirement that the
            # affected agency page is still linked publicly, including for 5xx.
            front = {'findings': [], 'triage': {'state': 'unknown', 'reasons': ['source_publication_unproved']}}
        add(row['site_id'], row['url'], row['observed_at'], row['observation_id'],
            front, 'agency_html', edges, row.get('technical'))

    # Two exact IDs may denote the same site through a proved permanent root
    # alias. Borrow only the dated historical proof, never promote the other
    # card's current CMS or merge identities. Keep the alias evidence explicit.
    for canonical in set(groups.values()):
        members = [site_id for site_id in by_id if groups[site_id] == canonical]
        proved = [site_id for site_id in members if wordpress[site_id]["state"] in DETECTED_STATES]
        if not proved:
            continue
        source_id = max(proved, key=lambda site_id: _date(wordpress[site_id]["proof"]["observed_at"]))
        alias_proofs = []
        if len(members) > 1:
            for alias in store.rows("SELECT id,observation_id,url,destination,status FROM aliases WHERE status IN (301,308)"):
                try:
                    source_key, target_key = site_key(alias["url"]), site_key(alias["destination"])
                    if (by_key.get(source_key) in members and by_key.get(target_key) in members
                            and urlsplit(alias["url"]).path in {"", "/"} and not urlsplit(alias["url"]).query
                            and urlsplit(alias["destination"]).path in {"", "/"} and not urlsplit(alias["destination"]).query):
                        alias_proofs.append(alias)
                except (ValueError, UnicodeError):
                    continue
        for site_id in members:
            if wordpress[site_id]["state"] not in DETECTED_STATES | {"currently_other_cms"}:
                wordpress[site_id] = {"state": "alias_historical_detected", "proof": wordpress[source_id]["proof"],
                                     "proof_site_id": source_id, "alias_proofs": alias_proofs}

    # Keep the existing client control queue finite and compatible with
    # create_refresh/path_check. Source pages are already observed separately.
    eligible = [site_id for site_id in by_id if site_id in client_ids and wordpress[site_id]["state"] in DETECTED_STATES]
    eligible_groups = {groups[site_id] for site_id in eligible}
    checked_groups = {groups[site_id] for site_id in checked if site_id in groups}
    ever_checked_groups = {groups[site_id] for site_id in ever_checked if site_id in groups}
    unchecked = []
    for canonical in sorted(eligible_groups - checked_groups):
        members = [site_id for site_id in eligible if groups[site_id] == canonical]
        # Prefer HTTPS when the alias is already proved; do not invent it.
        unchecked.append(sorted(members, key=lambda site_id: (not by_id[site_id]["site"].startswith("https://"), site_id))[0])
    dossiers, excluded, stale_groups = {}, [], set()
    for row in latest.values():
        site_id = row["site_id"]
        observed_at = _date(row["observed_at"])
        if observed_at is None or observed_at > clock:
            continue
        recent = _fresh(row["observed_at"], clock, max_age_hours)
        # Old observations may contribute ONLY to an aggregate count. They
        # cannot enter the current dossiers, exclusions or retry selections.
        assessments = helper_assessments if recent else historical_helpers
        row_excluded = excluded if recent else []
        if all_publication_proofs_are_helpers(publications.get((site_id, row['url']), []), assessments):
            row_excluded.append({'site_id': site_id, 'url': row['url'], 'reason': 'technical_helper_not_document'})
            continue
        if is_utility_url(row["url"]):
            row_excluded.append({"site_id": site_id, "url": row["url"], "reason": "technical_utility_not_document"})
            continue
        front = row["front"]
        if front.get("triage", {}).get("state") != "needs_review":
            if row.get("simultaneous_observations"):
                row_excluded.append({"site_id": site_id, "url": row["url"], "reason": "conflicting_channels_at_same_time",
                                     "observations": row["simultaneous_observations"]})
            continue
        if wordpress[site_id]["state"] not in DETECTED_STATES:
            row_excluded.append({"site_id": site_id, "url": row["url"], "reason": "wordpress_not_detected"})
            continue
        findings = []
        for finding in front.get("findings", []):
            missing = finding["code"] in {"http_page_missing", "declared_error_page"}
            if finding["code"] == "main_document_http_error":
                missing = any(proof.get("status") in {404, 410} for proof in finding.get("evidence", []))
            if missing:
                parsed = urlsplit(row["url"])
                root = parsed.path in {"", "/"} and not parsed.query
                published = False
                for edge in publications.get((site_id, row["url"]), []):
                    proof = edge.get("evidence", {})
                    if is_technical_helper_proof(proof, assessments):
                        continue
                    source_id = proof.get("source_observation_id")
                    if (proof.get("kind") != "published_internal_link" or not source_id
                            or proof.get("url") != row["url"]
                            or not _fresh(proof.get("source_observed_at"), clock if recent else observed_at, max_age_hours)):
                        continue
                    if source_id not in source_pages:
                        source_row = store.one("SELECT observed_at,page_json FROM observations WHERE id=?", (source_id,))
                        source_pages[source_id] = json.loads(source_row["page_json"]) if source_row else {}
                    source = source_pages[source_id]
                    if (source.get("status") == 200 and not source.get("error") and not source.get("external_redirect")
                            and source.get("final_url") == proof.get("source_url")
                            and source.get("fetched_at") == proof.get("source_observed_at")
                            and source.get("sha256") and source.get("sha256") == proof.get("source_sha256")):
                        published = True
                        # Retain a current publication even if the latest error
                        # was independently observed by the browser afterwards.
                        if recent and edge not in row["link_proofs"]:
                            row["link_proofs"].append(edge)
                if not root and not published:
                    row_excluded.append({"site_id": site_id, "url": row["url"], "reason": "unpublished_or_stale_reference_error"})
                    continue
            findings.append(finding)
        if not findings:
            continue
        canonical = groups[site_id]
        if not recent:
            stale_groups.add(canonical)
            continue
        dossier = dossiers.setdefault(canonical, {"canonical_site_id": canonical, "site_ids": [],
                                      "sites": [], "wordpress": [], "signals": []})
        if site_id not in dossier["site_ids"]:
            dossier["site_ids"].append(site_id)
            dossier["sites"].append(by_id[site_id]["site"])
            dossier["wordpress"].append({"site_id": site_id, **wordpress[site_id]})
        dossier["signals"].append({k: row[k] for k in ("site_id", "url", "observed_at", "observation_id", "channel", "link_proofs")} | {"findings": findings})
    sites = [dossiers[key] for key in sorted(dossiers)]
    client_groups = {groups[site_id] for site_id in client_ids if site_id in groups}
    agency_groups = {groups[site_id] for site_id in agency_ids if site_id in groups}
    for dossier in sites:
        canonical = dossier['canonical_site_id']
        dossier['roles'] = (['client'] if canonical in client_groups else []) + (['agency'] if canonical in agency_groups else [])
    return {"version": VERSION, "generated_at": clock.isoformat(timespec="seconds"), "max_age_hours": max_age_hours,
            "summary": {"count": len(sites), "max_age_hours": max_age_hours,
                        "corpus_sites_total": len(corpus["sites"]),
                        "eligible_wordpress_sites": len(eligible_groups),
                        "eligible_wordpress_identities": len(eligible),
                        "probable_wordpress_sites": sum(value["state"] == "probable" for site_id, value in wordpress.items() if site_id in client_ids),
                        "checked_wordpress_sites": len(eligible_groups & checked_groups),
                        "checked_wordpress_sites_total": len(eligible_groups & ever_checked_groups),
                        "checked_wordpress_sites_stale": len((eligible_groups & ever_checked_groups) - checked_groups),
                        "never_checked_wordpress_sites": len(eligible_groups - ever_checked_groups),
                        "unchecked_wordpress_sites": len(unchecked),
                        "stale_anomaly_sites": len(stale_groups - dossiers.keys()),
                        "client_anomaly_sites": sum('client' in dossier['roles'] for dossier in sites),
                        "agency_anomaly_sites": sum(dossier['roles'] == ['agency'] for dossier in sites),
                        "agency_channel_anomaly_sites": sum('agency' in dossier['roles'] for dossier in sites),
                        "agency_only_anomaly_sites": sum(dossier['roles'] == ['agency'] for dossier in sites),
                        "overlap_anomaly_sites": sum(len(dossier['roles']) == 2 for dossier in sites),
                        "source_missing_analyses": sources['summary']['missing_analyses']},
            "sites": sites, "eligible_wordpress_site_ids": eligible,
            "unchecked_wordpress_site_ids": unchecked, "excluded": excluded,
            "network_calls": 0,
            "limitations": ["Détection WordPress et anomalie sont deux preuves datées distinctes ; un historique ne certifie pas le CMS actuel.",
                            "Une URL manquante ne compte que racine reçue ou lien interne publié récemment ; aucune conclusion de panne globale.",
                            "Refus, erreurs réseau et états inconnus ne sont pas des anomalies comptées ; aucune compromission déduite.",
                            "Parcours historiques : sites WordPress éligibles ayant au moins une observation de parcours datée, même ancienne, dédupliqués comme les sites récents.",
                            "Constats anciens : compteur conservateur, sans dossiers ni sélection ; dernières observations anciennes encore admissibles, hors sites avec constat récent. Les preuves anciennes absentes, notamment les publications de pages propres aux agences, ne sont pas reconstituées.",
                            "Les propres pages des agences sont un canal distinct, sans relation cliente créée ; les contrôles en attente concernent le corpus clients.",
                            "Rapprochement limité aux alias permanents racine vers racine prouvés du même hôte avec/sans www."]}


def _save(store, manifest):
    manifest["updated_at"] = now()
    store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (PREFIX + manifest["id"], dumps(manifest)))


def _load(store, campaign_id):
    row = store.one("SELECT value FROM metadata WHERE key=?", (PREFIX + campaign_id,))
    if row is None:
        raise ValueError("Campagne d'anomalies inconnue")
    manifest = json.loads(row["value"])
    if manifest.get("version") != VERSION:
        raise ValueError("Version de campagne d'anomalies non reconnue")
    return manifest


def _campaign_options(limit, pages_per_site):
    if type(limit) is not int or not 1 <= limit <= MAX_SITES:
        raise ValueError("Sélection de 1 à 100 sites requise")
    if type(pages_per_site) is not int or not 1 <= pages_per_site <= MAX_PAGES_PER_SITE:
        raise ValueError(f"De 1 à {MAX_PAGES_PER_SITE} pages par site requises")


def create_anomaly_campaign(store, site_ids=None, *, limit=100, pages_per_site=DEFAULT_PAGES_PER_SITE):
    """Persist an explicit finite selection after a fresh eligibility report."""
    _campaign_options(limit, pages_per_site)
    if site_ids is not None and (not isinstance(site_ids, (list, tuple))
                                or any(type(site_id) is not int or site_id < 1 for site_id in site_ids)):
        raise ValueError("Liste d'identifiants de sites requise")
    inventory = wordpress_anomaly_report(store)
    return _create_campaign_from_inventory(store, inventory, site_ids, limit=limit, pages_per_site=pages_per_site)


def _create_campaign_from_inventory(store, inventory, site_ids=None, *, limit=100,
                                    pages_per_site=DEFAULT_PAGES_PER_SITE):
    """Create from a fresh internal inventory already computed by the worker.

    This private path avoids rebuilding the complete report while the worker
    atomically links a new child manifest to its parent. It is not a public
    eligibility override; source and human decisions remain checked at execution.
    """
    _campaign_options(limit, pages_per_site)
    if site_ids is None:
        site_ids = inventory["unchecked_wordpress_site_ids"][:limit]
    if not isinstance(site_ids, (list, tuple)) or any(type(site_id) is not int or site_id < 1 for site_id in site_ids):
        raise ValueError("Liste d'identifiants de sites requise")
    selected = list(dict.fromkeys(site_ids))
    if len(selected) > limit or not set(selected) <= set(inventory["eligible_wordpress_site_ids"]):
        raise ValueError("La sélection doit contenir des WordPress détectés actifs et respecter la limite")
    if not selected:
        raise ValueError("Aucun WordPress détecté restant à contrôler dans cette sélection")
    manifest = {"id": uuid.uuid4().hex[:12], "version": VERSION, "created_at": now(), "state": "pending",
                "site_ids": selected, "pages_per_site": pages_per_site, "selection_limit": limit,
                "max_child_batches": (len(selected) + 9) // 10,
                "max_gets": ((len(selected) + 9) // 10) * 200,
                "max_seconds": ((len(selected) + 9) // 10) * 600,
                "groups": [{"site_ids": selected[index:index + 10], "batch_id": None, "state": "pending"}
                           for index in range(0, len(selected), 10)]}
    with store.transaction():
        _save(store, manifest)
    return manifest["id"]


def anomaly_campaign_report(store, campaign_id):
    manifest = _load(store, campaign_id)
    children = [path_report(store, group["batch_id"]) for group in manifest["groups"] if group["batch_id"]]
    global_report = wordpress_anomaly_report(store)
    selected = set(manifest["site_ids"])
    return {"state": manifest["state"], "campaign": manifest, "children": children, "global": global_report,
            "summary": {"planned_sites": len(selected), "child_batches": len(children),
                        "finished_child_batches": sum(child["state"] in {"complete", "limited"} for child in children),
                        "http_gets": sum(child["summary"]["http_gets"] for child in children),
                        "elapsed_seconds": sum(child["elapsed_seconds"] for child in children),
                        "anomaly_sites_in_selection": sum(bool(selected & set(site["site_ids"])) for site in global_report["sites"]),
                        "global_anomaly_sites": global_report["summary"]["count"]}, "network_calls": 0}


def run_anomaly_campaign(store, campaign_id, *, collector=collect_page, progress=print, stop_after_batches=None,
                         include_report=True):
    """Resume the plan and optionally render its report from the persisted facts."""
    if stop_after_batches is not None and (type(stop_after_batches) is not int or stop_after_batches < 1):
        raise ValueError("stop_after_batches doit être un entier positif")
    manifest = _load(store, campaign_id)
    processed = 0
    try:
        manifest["state"] = "running"
        with store.transaction():
            _save(store, manifest)
        for group in manifest["groups"]:
            if group["state"] in {"complete", "limited"}:
                continue
            if group["batch_id"] is None:
                # The child and its manifest pointer are committed together.
                with store.transaction():
                    group["batch_id"] = create_path_check(store, "all", group["site_ids"], manifest["pages_per_site"])
                    _save(store, manifest)
            batch = store.batch(group["batch_id"])
            if batch["state"] not in {"complete", "limited"}:
                progress("Campagne %s : contrôle %s de %s site(s)" % (campaign_id, group["batch_id"], len(group["site_ids"])))
                run_path_check(store, group["batch_id"], collector=collector, progress=progress)
            group["state"] = store.batch(group["batch_id"])["state"]
            processed += 1
            with store.transaction():
                _save(store, manifest)
            if stop_after_batches is not None and processed >= stop_after_batches:
                break
        states = {group["state"] for group in manifest["groups"]}
        manifest["state"] = ("complete" if states <= {"complete"} else "limited" if states <= {"complete", "limited"} else "paused")
    except BaseException:
        manifest["state"] = "interrupted"
        raise
    finally:
        with store.transaction():
            _save(store, manifest)
    if include_report:
        return anomaly_campaign_report(store, campaign_id)
    return {"state": manifest["state"], "campaign": manifest}
