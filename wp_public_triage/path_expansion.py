"""A bounded second pass over published URLs omitted by earlier path checks.

Each URL is committed once per owner. The existing path checker supplies GET
protections, observations and analyses; this planner never invents a destination
or rewrites the quota of a previous child.
"""
from __future__ import annotations

from copy import deepcopy
from collections import Counter
from datetime import timedelta
import json
import re
from urllib.parse import unquote, urlsplit

from .anomaly_campaign import _clock, _date, _fresh, _groups, wordpress_anomaly_report
from .collection import collect_page, normalize_url
from .link_policy import is_technical_helper_proof, read_link_policy_assessments
from .paths import (LIMITS, MAX_PAGES_PER_SITE, VERSION as PATH_VERSION, _EXCLUDED, _scope_for_task, _selection,
                    is_utility_url, path_report, run_path_check)
from .qualification import _page_for_analysis
from .refresh import _is_refusal
from .storage import dumps, site_key


VERSION = "published-path-expansion-1"
SITE_ORDER_VERSION = "canonical-coverage-1"
_DIRECT_CONTACT = re.compile(r"(?:^|/)(?:contact(?:ez(?:-nous)?)?|contact-us|nous-contacter|devis|rendez-vous)(?:[./_-]|$)", re.I)


class NoExpansionCandidates(ValueError):
    """No remaining admissible URL, distinct from an invalid configuration."""


def _options(owner, limit, pages_per_site, max_age_hours):
    if not isinstance(owner, str) or not 1 <= len(owner) <= 100 or any(ord(c) < 32 for c in owner):
        raise ValueError("Propriétaire de passe invalide")
    if type(limit) is not int or not 1 <= limit <= LIMITS["max_sites"]:
        raise ValueError("Sélection de 1 à 10 sites requise")
    if type(pages_per_site) is not int or not 1 <= pages_per_site <= LIMITS["pages_per_site"]:
        raise ValueError(f"De 1 à {MAX_PAGES_PER_SITE} nouvelles pages par site requises")
    if type(max_age_hours) is not int or not 1 <= max_age_hours <= 48:
        raise ValueError("Publication récente de 1 à 48 heures requise")


def _rank(link):
    # A literal contact route precedes product links whose button says devis.
    path = urlsplit(link["url"]).path
    return (0 if _DIRECT_CONTACT.search(path) else 1 if link["role"] == "contact"
            else 2 if link["role"] == "service" else 3, path.count("/"), link["url"])


def _stored_links(row, page, helper_assessments=None):
    """Reuse bounded parser facts only with their exact complete source response."""
    result = json.loads(row["result_json"])
    if (result.get("technical", {}).get("public_state", {}).get("state") != "observable"
            or any(page.get(key) for key in ("raw_expired", "truncated", "compressed", "external_redirect"))):
        return []
    source = page.get("final_url") or row["url"]
    links = []
    for link in result.get("links", {}).get("links", []):
        if (link.get("source_url") != source or link.get("source_observed_at") != row["observed_at"]
                or link.get("source_sha256") != page.get("sha256")):
            continue
        if is_technical_helper_proof(link, helper_assessments or {}, source_observation_id=row['id']):
            continue
        try:
            url = normalize_url(link["url"])
            parsed = urlsplit(url)
            if (url != link["url"] or parsed.netloc != urlsplit(source).netloc
                    or site_key(url) != site_key(source) or parsed.query
                    or is_utility_url(url) or _EXCLUDED.search(unquote(parsed.path))):
                continue
        except (ValueError, UnicodeError, KeyError, TypeError):
            continue
        links.append(link)
    return links


def expansion_candidates(store, *, owner="global", limit=10, pages_per_site=2,
                         max_age_hours=48, as_of=None, inventory=None):
    """Return seed evidence and backlog without network or SQLite mutation."""
    _options(owner, limit, pages_per_site, max_age_hours)
    clock = _clock(as_of)
    helper_assessments = read_link_policy_assessments(store, as_of=clock, max_age_hours=max_age_hours)
    inventory = inventory if inventory is not None else wordpress_anomaly_report(store, as_of=clock)
    qualified = {sid for case in inventory["sites"] for sid in case.get("site_ids", [])}
    eligible = set(inventory["eligible_wordpress_site_ids"]) - qualified
    identities = store.rows("SELECT id site_id,identity_key site FROM sites")
    groups = _groups(store, identities)
    excluded_groups = {groups[sid] for sid in qualified if sid in groups}
    eligible = {sid for sid in eligible if groups.get(sid) not in excluded_groups}
    # Committed expansion destinations are never granted a replacement quota,
    # including a pending URL in a child that hit its original limit.
    committed_rows = store.rows("""SELECT t.url,
        (SELECT json_extract(e.evidence_json,'$.site_id') FROM task_edges e
         WHERE e.task_id=t.id ORDER BY e.id LIMIT 1) site_id
        FROM tasks t JOIN batches b ON b.id=t.batch_id
        WHERE json_extract(b.config_json,'$.expansion_policy')=?
        AND json_extract(b.config_json,'$.expansion_owner')=?""", (VERSION, owner))
    committed = {r["url"] for r in committed_rows}
    # Count every committed destination, including unfinished or limited
    # children. Breadth must never grant a replacement quota after interruption.
    committed_by_site = Counter(sid for sid, _ in {
        (groups.get(r["site_id"], r["site_id"]), r["url"])
        for r in committed_rows if type(r["site_id"]) is int})
    pending = {r["url"] for r in store.rows("""SELECT t.url FROM tasks t JOIN batches b ON b.id=t.batch_id
        WHERE t.state IN ('pending','running') AND b.state IN ('pending','running','paused','interrupted')""")}
    latest, undated_refusals = {}, set()
    for row in store.rows("""SELECT o.id,o.observed_at,t.url,
        json_extract(o.page_json,'$.requested_url') requested_url,
        json_extract(o.page_json,'$.final_url') final_url,
        json_extract(o.page_json,'$.status') status,json_extract(o.page_json,'$.error') error,
        json_extract(o.page_json,'$.profile') profile,
        json_extract(o.extraction_json,'$.coverage.challenge') challenge
        FROM observations o JOIN tasks t ON t.id=o.task_id"""):
        date = _date(row["observed_at"])
        if date is None or date > clock:
            if row["profile"] == "direct" and _is_refusal(row, {"coverage": {"challenge": row["challenge"]}}):
                undated_refusals.update({row["url"], row["requested_url"], row["final_url"]} - {None})
            continue
        for url in {row["url"], row["requested_url"], row["final_url"]} - {None}:
            previous = latest.get(url)
            if previous is None or (date, row["id"]) > previous[:2]:
                latest[url] = (date, row["id"])
    recent = {url for url, (date, _) in latest.items() if clock - timedelta(hours=max_age_hours) <= date <= clock}
    configs, candidates = {}, {}
    rows = store.rows("""SELECT o.*,a.result_json,t.id source_task_id,t.batch_id,t.agency_id,t.kind,t.url,t.depth
        FROM path_analyses a JOIN observations o ON o.id=a.observation_id JOIN tasks t ON t.id=o.task_id
        JOIN batches b ON b.id=t.batch_id WHERE a.analyzer_version=?
        AND json_extract(b.config_json,'$.expansion_policy') IS NULL ORDER BY o.id DESC""", (PATH_VERSION,))
    for row in rows:
        if not _fresh(row["observed_at"], clock, max_age_hours):
            continue
        page = _page_for_analysis(row)
        source_url = page.get("final_url") or row["url"]
        if latest.get(source_url, (None, None))[1] != row["id"]:
            continue
        if (page.get("status") != 200 or page.get("error") or not page.get("sha256")
                or page.get("fetched_at") != row["observed_at"]):
            continue
        if row["batch_id"] not in configs:
            configs[row["batch_id"]] = store.batch(row["batch_id"])
        batch = configs[row["batch_id"]]
        selected = _selection(store, batch, {"id": row["source_task_id"]})
        sid = selected["site_id"]
        if sid not in eligible:
            continue
        allowed = _scope_for_task(store, selected, {"id": row["source_task_id"]}, page, row["id"])
        for link in _stored_links(row, page, helper_assessments):
            url = link["url"]
            if (url in recent or url in undated_refusals or url in committed or url in pending
                    or site_key(url) not in allowed):
                continue
            if url == normalize_url(source_url):
                continue
            # Do not spend a second pass on legal notices or home links merely
            # to fill a quota. Other actual documents remain eligible.
            if link["role"] in {"home", "legal"}:
                continue
            key = (sid, url)
            proof = {"kind": "published_internal_link", "site_id": sid,
                     "source_observation_id": row["id"], **link,
                     "expansion_policy": VERSION, "source_batch_id": row["batch_id"],
                     "selection_reason": "unvisited_published_document"}
            if allowed[site_key(url)] is not None:
                proof["scope_alias_observation_id"] = allowed[site_key(url)]
            item = candidates.setdefault(key, {"site_id": sid, "canonical_site_id": groups.get(sid, sid),
                "url": url, "selection": deepcopy(selected), "source_batch_id": row["batch_id"],
                "rank": _rank(link), "proofs": []})
            item["rank"] = min(item["rank"], _rank(link))
            if proof not in [p["evidence"] for p in item["proofs"]]:
                item["proofs"].append({"parent_task_id": row["source_task_id"], "evidence": proof})
    by_site = {}
    for candidate in sorted(candidates.values(), key=lambda c: c["rank"]):
        by_site.setdefault(candidate["canonical_site_id"], []).append(candidate)
    # Keep a single exact source identity in each child selection. Proven aliases
    # deduplicate the site, but must not create edges naming a missing selection.
    for canonical, options in list(by_site.items()):
        identities = {}
        for candidate in options:
            identities.setdefault(candidate["site_id"], []).append(candidate)
        preferred = min(identities, key=lambda sid: (identities[sid][0]["rank"], -len(identities[sid]), sid))
        by_site[canonical] = identities[preferred]
    ordered = sorted(by_site, key=lambda sid: (committed_by_site[sid], by_site[sid][0]["rank"], sid))
    sites = [{"site_id": by_site[sid][0]["site_id"], "canonical_site_id": sid,
              "candidates": by_site[sid][:pages_per_site]} for sid in ordered[:limit]]
    return {"version": VERSION, "generated_at": clock.isoformat(timespec="seconds"), "owner": owner,
            "sites": sites, "network_calls": 0,
            "summary": {"remaining_sites": len(by_site),
                        "remaining_urls": len({(c["canonical_site_id"], c["url"]) for c in candidates.values()}),
                        "selected_sites": len(sites), "selected_urls": sum(len(s["candidates"]) for s in sites)}}


def create_path_expansion(store, *, owner="global", limit=10, pages_per_site=2,
                          max_age_hours=48, as_of=None, inventory=None):
    """Commit one bounded child, or resume the same unfinished child for owner."""
    _options(owner, limit, pages_per_site, max_age_hours)
    with store.transaction():
        previous = store.one("""SELECT id FROM batches WHERE source='path_check'
            AND json_extract(config_json,'$.expansion_policy')=?
            AND json_extract(config_json,'$.expansion_owner')=?
            AND state NOT IN ('complete','limited') ORDER BY rowid LIMIT 1""", (VERSION, owner))
        if previous:
            return previous["id"]
        plan = expansion_candidates(store, owner=owner, limit=limit, pages_per_site=pages_per_site,
                                    max_age_hours=max_age_hours, as_of=as_of, inventory=inventory)
        if not plan["sites"]:
            raise NoExpansionCandidates("Aucune URL publiée récente restant à contrôler")
        seeds = [c for site in plan["sites"] for c in site["candidates"]]
        parents = {seed["source_batch_id"]: store.batch(seed["source_batch_id"]) for seed in seeds}
        selected = []
        for site in plan["sites"]:
            selection = deepcopy(site["candidates"][0]["selection"])
            selection["expansion_urls"] = [c["url"] for c in site["candidates"]]
            selected.append(selection)
        first = next(iter(parents.values()))["config"]
        config = {**deepcopy(first), **LIMITS, "pages_per_site": pages_per_site,
                  "path_policy": PATH_VERSION, "expansion_policy": VERSION, "expansion_owner": owner,
                  "expansion_site_order_policy": SITE_ORDER_VERSION,
                  "expansion_source_batch_ids": sorted(parents), "refresh_selections": selected,
                  "expansion_plan_summary": plan["summary"], "expansion_planned_at": plan["generated_at"]}
        child = store.create_batch(config, source="path_check")
        for seed in seeds:
            # Seed at the existing depth ceiling: these exact committed links
            # are the complete child, with no automatic descendants or roots.
            for proof in seed["proofs"]:
                store.enqueue(child, seed["selection"]["agency_id"], seed["url"], "site_page",
                              depth=LIMITS["max_depth"], priority=10 + seed["rank"][0],
                              parent_task_id=proof["parent_task_id"], evidence=proof["evidence"])
        return child


def path_expansion_report(store, batch_id):
    batch = store.batch(batch_id)
    if batch["source"] != "path_check" or batch["config"].get("expansion_policy") != VERSION:
        raise ValueError("Le lot n'est pas une extension de liens publiés")
    return {**path_report(store, batch_id), "expansion_owner": batch["config"]["expansion_owner"],
            "expansion_plan_summary": batch["config"]["expansion_plan_summary"]}


def run_path_expansion(store, batch_id, *, collector=collect_page, progress=print, stop_after=None):
    path_expansion_report(store, batch_id)
    return run_path_check(store, batch_id, collector=collector, progress=progress, stop_after=stop_after)
