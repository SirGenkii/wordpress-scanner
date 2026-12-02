"""Read small campaign counters from its persisted manifests and ledger."""

import json

from .collection import host_key, normalize_url
from .paths import VERSION as PATH_ANALYSIS_VERSION
from .storage import dumps


def _steps(manifest):
    for field in ("steps", "priority_queue"):
        value = manifest.get(field)
        if isinstance(value, list):
            yield from (step for step in value if isinstance(step, dict))


def _tracking_batches(store, manifest, job, cache):
    """Follow only batches linked to the requested campaign, including older lots."""
    sources, current_paths, previous_paths = set(), set(), set()
    plans, seen = [manifest], set()
    path_runs = job.get("path_campaigns")
    paths_initialized = isinstance(path_runs, list)

    def follow(prefix, ident):
        if not isinstance(ident, str) or not 1 <= len(ident) <= 100:
            return
        key = prefix + ident
        if key in seen:
            return
        seen.add(key)
        if key not in cache:
            row = store.one("SELECT value FROM metadata WHERE key=?", (key,))
            cache[key] = json.loads(row["value"]) if row else None
        if isinstance(cache[key], dict):
            plans.append(cache[key])

    if paths_initialized:
        for path_run in path_runs:
            if isinstance(path_run, dict):
                follow("anomaly_campaign:", path_run.get("id"))

    while plans:
        plan = plans.pop()
        for step in _steps(plan):
            kind = step.get("kind")
            ident = step.get("id")
            batch_id = step.get("batch_id")
            if kind in {"search", "business", "errors"}:
                batch_id = batch_id or (ident if kind == "errors" else None)
                if isinstance(batch_id, str):
                    sources.add(batch_id)
            elif kind == "expansion":
                follow("corpus_expansion:", ident)
            elif kind == "paths":
                follow("anomaly_campaign:", ident)
            elif kind == "public_paths":
                batch_id = batch_id or ident
                if isinstance(batch_id, str):
                    current_paths.add(batch_id)
        groups = plan.get("groups")
        if not isinstance(groups, list):
            continue
        paths_initialized = True
        for group in groups:
            if not isinstance(group, dict):
                continue
            if isinstance(group.get("batch_id"), str):
                current_paths.add(group["batch_id"])
            history = group.get("batch_history")
            if isinstance(history, list):
                previous_paths.update(batch_id for batch_id in history if isinstance(batch_id, str))
    return sources, current_paths, previous_paths, paths_initialized


def _path_counts(store, current, previous, initialized):
    if not initialized and not current and not previous:
        return dict.fromkeys(("pages_checked", "pages_unobserved", "pages_local_error", "pages_pending"))
    # Rank by the date of the observation rather than the task's resumption date.
    # A fallback to the status scalar in page_json covers the interval between
    # committing an observation and committing its separate analysis.
    return store.one("""
        WITH active_tasks AS (
            SELECT t.id, t.url, t.state, t.error
            FROM json_each(?) j JOIN batches b ON b.id=j.value AND b.source='path_check'
            JOIN tasks t ON t.batch_id=b.id WHERE t.kind='site_page'
        ), old_tasks AS (
            SELECT t.id, t.url, t.state, t.error
            FROM json_each(?) j JOIN batches b ON b.id=j.value AND b.source='path_check'
            JOIN tasks t ON t.batch_id=b.id WHERE t.kind='site_page'
        ), tasks_in_scope AS (
            SELECT * FROM active_tasks UNION ALL SELECT * FROM old_tasks
        ), ranked AS (
            SELECT t.error, o.id AS observation_id,
                   ROW_NUMBER() OVER (PARTITION BY t.url ORDER BY julianday(o.observed_at) DESC, o.id DESC) AS position
            FROM tasks_in_scope t JOIN observations o ON o.task_id=t.id
        ), latest AS (
            SELECT r.error, CASE WHEN a.id IS NOT NULL
                THEN json_extract(a.result_json, '$.technical.public_state.status')
                ELSE json_extract(o.page_json, '$.status') END AS status
            FROM ranked r JOIN observations o ON o.id=r.observation_id
            LEFT JOIN path_analyses a ON a.observation_id=r.observation_id AND a.analyzer_version=?
            WHERE r.position=1
        )
        SELECT COUNT(CASE WHEN typeof(status)='integer' AND status BETWEEN 100 AND 599 THEN 1 END) pages_checked,
               COUNT(CASE WHEN NOT (typeof(status)='integer' AND status BETWEEN 100 AND 599) THEN 1 END) pages_unobserved,
               COUNT(CASE WHEN NOT (typeof(status)='integer' AND status BETWEEN 100 AND 599)
                   AND error LIKE 'Échec du collecteur (%' THEN 1 END) pages_local_error,
               (SELECT COUNT(DISTINCT url) FROM active_tasks WHERE state IN ('pending', 'running')) pages_pending
        FROM latest
    """, (dumps(sorted(current)), dumps(sorted(previous - current)), PATH_ANALYSIS_VERSION))


def _discovery_count(store, sources):
    if not sources:
        return None
    row = store.one("""
        WITH source_batches AS (
            SELECT b.id FROM json_each(?) j JOIN batches b ON b.id=j.value
            WHERE b.source IN ('dataforseo', 'business', 'firecrawl')
        )
        SELECT (SELECT COUNT(*) FROM source_batches b JOIN discoveries d ON d.batch_id=b.id) AS results,
               EXISTS (SELECT 1 FROM source_batches b JOIN api_calls a ON a.batch_id=b.id
                    WHERE a.state='done' AND (a.operation IN ('search', 'business_listings', 'technology', 'firecrawl_search')
                         OR (a.operation='search_result' AND json_extract(a.result_json,'$.state')='done'))) AS received
    """, (dumps(sorted(sources)),))
    return row["results"] if row["results"] or row["received"] else None


def _discovery_metrics(store, sources, *, ordinary):
    """Aggregate the diversity of ordinary search results, never expose URLs.

    A distinct normalized host is a search-result metric: it is not proof of
    a new business, a portfolio relation or a new site in the corpus.
    """
    empty = dict.fromkeys(("discovery_results", "discovery_unique_hosts",
                           "discovery_repeated_host_results", "discovery_unusable_results"))
    if not sources:
        return empty
    if not ordinary:
        return {**empty, "discovery_results": _discovery_count(store, sources)}
    rows = store.rows("""
        WITH source_batches AS (
            SELECT b.id FROM json_each(?) j JOIN batches b ON b.id=j.value
            WHERE b.source IN ('dataforseo', 'business', 'firecrawl')
        ), grouped AS (
            SELECT d.url, COUNT(*) n FROM source_batches b
            JOIN discoveries d ON d.batch_id=b.id GROUP BY d.url
        ), receipt AS (
            SELECT EXISTS (SELECT 1 FROM source_batches b JOIN api_calls a ON a.batch_id=b.id
                WHERE a.state='done' AND (a.operation IN ('search', 'firecrawl_search')
                    OR (a.operation='search_result' AND json_extract(a.result_json,'$.state')='done'))) AS received
        )
        SELECT grouped.url, COALESCE(grouped.n, 0) n, receipt.received
        FROM receipt LEFT JOIN grouped ON 1=1
    """, (dumps(sorted(sources)),))
    total = sum(row["n"] for row in rows)
    if not total and not rows[0]["received"]:
        return empty
    hosts, unusable = set(), 0
    for row in rows:
        if not row["n"]:
            continue
        try:
            hosts.add(host_key(normalize_url(row["url"])))
        except (ValueError, TypeError, UnicodeError):
            unusable += row["n"]
    return {"discovery_results": total,
            "discovery_unique_hosts": len(hosts),
            "discovery_repeated_host_results": total - unusable - len(hosts),
            "discovery_unusable_results": unusable}


def campaign_tracking(store, manifest, job, *, cache):
    """Keep the queued, attempted and received counts distinct and in scope."""
    job = job or {}
    lane = job.get("provider_lane") or {}
    sites = job.get("path_site_ids")
    worker = manifest.get("worker") or {}
    sources, current, previous, paths_initialized = _tracking_batches(store, manifest, job, cache)
    channel = job.get("payload", {}).get("channel") or manifest.get("discovery_channel")
    return {
        "phase": job.get("phase") or worker.get("phase"),
        "finished_at": job.get("finished_at") or manifest.get("finished_at"),
        "last_activity_at": job.get("last_activity_at") or job.get("last_checkpoint_at") or manifest.get("updated_at"),
        "next_at": job.get("not_before") or manifest.get("not_before") or lane.get("not_before"),
        "selected_sites": len({site for site in sites if type(site) is int}) if isinstance(sites, list) else None,
        **_discovery_metrics(store, sources, ordinary=channel in {"agency", "business"}),
        **_path_counts(store, current, previous, paths_initialized),
    }
