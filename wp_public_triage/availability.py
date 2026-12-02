"""Read-only overview of ordinary HTTP availability observations.

This is not an incident/security or commercial scoring catalogue. It projects
only status families and dates from existing analyses; no page bodies, source
code, diagnostics, finding details, versions or failing URL paths are returned.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from urllib.parse import urlsplit

from .collection import normalize_url
from .incident_priorities import _site_scope
from .prospects import _public_url
from .storage import site_key

FRESH_HOURS = 48
FILTERS = {"server", "all", "missing"}
PERIODS = {"all", "recent", "historical"}


def _date(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def _url(value):
    try:
        if _public_url(value) is not None:
            return normalize_url(value)
    except (ValueError, TypeError, UnicodeError):
        pass
    return None


def _root(url):
    parsed = urlsplit(url)
    return parsed.path in {"", "/"} and not parsed.query


# All observed public documents participate in precedence, including those
# that have no analysis yet. Only known roots and proven published paths can
# supply availability rows. Never read the multi-gigabyte page_json column.
_ROWS = """
WITH root_urls AS MATERIALIZED (
    SELECT identity_key url FROM sites UNION SELECT identity_key || '/' FROM sites
), checked_urls AS MATERIALIZED (
    SELECT url FROM root_urls UNION SELECT url FROM tasks WHERE kind='site_page'
)
SELECT o.id, o.observed_at, t.url, t.kind,
       COALESCE(json_extract(f.result_json,'$.source_url'),
                json_extract(a.result_json,'$.source_url'),
                json_extract(p.result_json,'$.technical.source_url'),
                json_extract(s.result_json,'$.technical.source_url')) final_url,
       COALESCE(json_extract(f.result_json,'$.public_state.state'),
                json_extract(a.result_json,'$.public_state.state'),
                json_extract(p.result_json,'$.technical.public_state.state'),
                json_extract(s.result_json,'$.technical.public_state.state')) public_state,
       COALESCE(json_extract(f.result_json,'$.public_state.status'),
                json_extract(a.result_json,'$.public_state.status'),
                json_extract(p.result_json,'$.technical.public_state.status'),
                json_extract(s.result_json,'$.technical.public_state.status')) status,
       COALESCE(json_extract(a.result_json,'$.cms.name'),
                json_extract(p.result_json,'$.technical.cms.name'),
                json_extract(s.result_json,'$.technical.cms.name')) cms_name,
       COALESCE(json_extract(a.result_json,'$.cms.state'),
                json_extract(p.result_json,'$.technical.cms.state'),
                json_extract(s.result_json,'$.technical.cms.state')) cms_state,
       COALESCE(json_array_length(a.result_json,'$.cms.evidence'),
                json_array_length(p.result_json,'$.technical.cms.evidence'),
                json_array_length(s.result_json,'$.technical.cms.evidence')) cms_evidence
FROM tasks t JOIN observations o ON o.task_id=t.id
LEFT JOIN technical_analyses a ON a.id=(SELECT MAX(id) FROM technical_analyses WHERE observation_id=o.id)
LEFT JOIN front_analyses f ON f.id=(SELECT MAX(id) FROM front_analyses WHERE observation_id=o.id)
LEFT JOIN path_analyses p ON p.id=(SELECT MAX(id) FROM path_analyses WHERE observation_id=o.id)
LEFT JOIN source_analyses s ON a.id IS NULL AND p.id IS NULL
    AND t.url IN (SELECT url FROM root_urls)
    AND s.id=(SELECT MAX(id) FROM source_analyses WHERE observation_id=o.id)
WHERE t.url IN (SELECT url FROM checked_urls) AND t.kind IN ('client','agency','qualification','portfolio','project','site_page','business_identity')
"""


def _publication_proofs(store, by_identity, groups, latest, candidates):
    """Recognize stored same-site public link receipts, not guessed paths.

    A newer observation of the publishing page without a corresponding receipt
    makes its old receipt insufficient for this overview.
    """
    if not candidates:
        return set()
    proofs = set()
    for row in store.rows("""
        SELECT child.url, obs.id observation_id, obs.observed_at,
               json_extract(e.evidence_json,'$.source_observation_id') source_id,
               json_extract(e.evidence_json,'$.source_url') source_url,
               json_extract(e.evidence_json,'$.source_observed_at') source_at,
               json_extract(e.evidence_json,'$.url') linked_url,
               json_extract(e.evidence_json,'$.site_id') site_id,
               parent.observed_at parent_at, parent_task.url parent_url
        FROM task_edges e JOIN tasks child ON child.id=e.task_id
        JOIN observations obs ON obs.task_id=child.id
        JOIN observations parent ON parent.id=json_extract(e.evidence_json,'$.source_observation_id')
        JOIN tasks parent_task ON parent_task.id=parent.task_id AND parent_task.id=e.parent_task_id
        WHERE child.kind='site_page'
          AND json_extract(e.evidence_json,'$.kind')='published_internal_link'
          AND obs.id IN (SELECT value FROM json_each(?))
        """, (json.dumps(sorted(candidates)),)):
        url, source = _url(row["url"]), _url(row["source_url"])
        at, source_at = _date(row["observed_at"]), _date(row["source_at"])
        if (not url or not source or _url(row["linked_url"]) != url or not at
                or not source_at or source_at != _date(row["parent_at"]) or source_at > at):
            continue
        group = groups.get(by_identity.get(site_key(url)))
        if (group is None or groups.get(row["site_id"]) != group
                or groups.get(by_identity.get(site_key(source))) != group):
            continue
        latest_source = latest.get((group, source))
        if (latest_source is None or latest_source["at"] > source_at
                or latest_source["public_state"] != "observable" or latest_source["status"] != 200
                or not latest_source["same_site"] or _url(row["parent_url"]) != source):
            continue
        proofs.add(row["observation_id"])
    return proofs


def availability_catalog(store, *, category="server", period="all", search="", limit=25, offset=0, as_of=None):
    """One row per proven site identity, with no new observations or decisions."""
    if category not in FILTERS or period not in PERIODS:
        raise ValueError("Filtre de disponibilité invalide")
    if (type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int
            or not 0 <= offset <= 1_000_000 or not isinstance(search, str) or len(search) > 120):
        raise ValueError("Pagination ou recherche invalide")
    clock = as_of or datetime.now(timezone.utc)
    if not isinstance(clock, datetime) or clock.tzinfo is None:
        raise ValueError("Date avec fuseau requise")
    clock = clock.astimezone(timezone.utc)
    cutoff = clock - timedelta(hours=FRESH_HOURS)
    # Coherent read snapshot across grouping, observations and published links.
    own = not store.db.in_transaction
    if own:
        store.db.execute("BEGIN")
    try:
        groups, excluded = _site_scope(store)
        identities = {r["id"]: r["identity_key"] for r in store.rows("SELECT id,identity_key FROM sites")}
        by_identity = {value: key for key, value in identities.items() if _url(value)}
        latest, cms, cms_candidates = {}, {}, []
        for row in store.rows(_ROWS):
            url, at = _url(row["url"]), _date(row["observed_at"])
            if not url or not at or at > clock:
                continue
            group = groups.get(by_identity.get(site_key(url)))
            if group is None or group in excluded:
                continue
            key, order = (group, url), (at, row["id"])
            final = _url(row["final_url"])
            same_site = final and groups.get(by_identity.get(site_key(final))) == group
            if key not in latest or order > latest[key]["order"]:
                latest[key] = {**row, "at": at, "order": order, "same_site": bool(same_site)}
            if (same_site and row["public_state"] in {"observable", "partial", "http_error"}
                    and row["cms_state"] == "detected" and row["cms_evidence"]
                    and isinstance(row["cms_name"], str) and row["cms_name"]):
                if _root(url):
                    if group not in cms or order > cms[group][0]:
                        cms[group] = (order, row["cms_name"])
                else:
                    cms_candidates.append((group, url, order, row["cms_name"]))
        # A proved root CMS remains authoritative. A published path can supply
        # a historical CMS proof only in the absence of a root detection.
        fallback = [item for item in cms_candidates if item[0] not in cms]
        candidates = {item[2][1] for item in fallback}
        candidates.update(row["id"] for (_, url), row in latest.items()
                          if not _root(url) and row["same_site"] and row["public_state"] == "http_error"
                          and type(row["status"]) is int
                          and (row["status"] in {404, 410} or 500 <= row["status"] <= 599))
        publications = _publication_proofs(store, by_identity, groups, latest, candidates)
        for group, url, order, name in fallback:
            if order[1] in publications and (group not in cms or order > cms[group][0]):
                cms[group] = (order, name)
    finally:
        if own:
            store.db.rollback()

    # For proved www/bare (or scheme) aliases, a later root response supersedes
    # the older one. The exact path observations are not merged across aliases.
    newest_root = {}
    for (group, url), row in latest.items():
        if _root(url) and (group not in newest_root or row["order"] > newest_root[group]):
            newest_root[group] = row["order"]
    findings = defaultdict(list)
    for (group, url), row in latest.items():
        if _root(url) and row["order"] != newest_root[group]:
            continue
        if cms.get(group, (None, None))[1] != "WordPress":
            continue
        status = row["status"]
        if not row["same_site"] or row["public_state"] != "http_error" or type(status) is not int:
            continue
        if not _root(url):
            if row["id"] not in publications:
                continue
            # A dated, old 404 on a subpage is not evidence of a currently
            # published missing page. Keep it outside this catalogue.
            if status in {404, 410} and row["at"] < cutoff:
                continue
        if status == 503:
            kind = "temporary"
        elif 500 <= status <= 599:
            kind = "server"
        elif status in {404, 410}:
            kind = "missing"
        else:
            continue
        findings[group].append((kind, row["at"]))

    rows = []
    counts = {"server": 0, "temporary": 0, "missing": 0}
    for group, signals in findings.items():
        site = identities[group]
        if not _url(site) or search.strip().casefold() not in site.casefold():
            continue
        if period != "all":
            signals = [(kind, at) for kind, at in signals
                       if (at >= cutoff) == (period == "recent")]
        if not signals:
            continue
        kinds = {kind for kind, _ in signals}
        kind = "server" if "server" in kinds else "temporary" if "temporary" in kinds else "missing"
        counts[kind] += 1
        if (category == "server" and kind == "missing") or (category == "missing" and kind != "missing"):
            continue
        relevant = [at for signal_kind, at in signals if signal_kind == kind]
        last = max(relevant)
        rows.append({"site": site, "category": kind, "observed_at": last.isoformat(),
                     "freshness": "recent" if last >= cutoff else "historical",
                     "wordpress_observed_at": cms[group][0][0].isoformat()})
    # Neutral chronology; no technical severity, commercial score or bulk export.
    rows.sort(key=lambda row: (-_date(row["observed_at"]).timestamp(), row["site"]))
    total = len(rows)
    return {"available": True, "generated_at": clock.isoformat(), "fresh_hours": FRESH_HOURS,
            "counts": counts, "total": total, "limit": limit, "offset": offset,
            "next_offset": offset + limit if offset + limit < total else None,
            "sites": rows[offset:offset + limit]}
