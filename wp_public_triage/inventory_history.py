"""Bounded history of aggregate inventory snapshots, never a list of sites.

A point exists only when a report was actually published or retained in a
manifest. Old summaries lacking the newer historical counters leave them
unknown. No observation is reclassified, reconstructed, or deleted here.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json

from .storage import dumps


VERSION = "inventory-history-1"
KEY = "inventory_history"
MAX_RETAINED_POINTS = 2048
DEFAULT_LIMIT = 120
MAX_LIMIT = 500
FIELDS = (
    "corpus_sites_total",
    "eligible_wordpress_sites",
    "checked_wordpress_sites_total",
    "checked_wordpress_sites",
    "checked_wordpress_sites_stale",
    "never_checked_wordpress_sites",
    "unchecked_wordpress_sites",
    "stale_anomaly_sites",
    "count",
    "max_age_hours",
)
PRIORITY = {"job": 0, "research": 1, "managed": 2, "checkpoint": 3}


def _json(value, fallback=None):
    try:
        return json.loads(value) if isinstance(value, str) else fallback
    except (ValueError, TypeError):
        return fallback


def _timestamp(value):
    try:
        date = datetime.fromisoformat(value)
        return (date.astimezone(timezone.utc).isoformat(timespec="microseconds")
                if date.tzinfo is not None else None)
    except (ValueError, TypeError, OverflowError):
        return None


def _point(timestamp, summary, source):
    timestamp = _timestamp(timestamp)
    if timestamp is None or not isinstance(summary, dict) or source not in PRIORITY:
        return None
    values = {
        field: (value if type(value := summary.get(field)) is int
                and value >= 0 and (field != "max_age_hours" or 1 <= value <= 168)
                else None)
        for field in FIELDS
    }
    if all(values[field] is None for field in FIELDS if field != "max_age_hours"):
        return None
    return {
        "generated_at": timestamp,
        "source": source,
        "date_basis": "last_checkpoint_at" if source == "job" else "generated_at",
        "summary": values,
    }


def _stored(store):
    row = store.one("SELECT value FROM metadata WHERE key=?", (KEY,))
    document = _json(row["value"], {}) if row else {}
    if (not isinstance(document, dict) or document.get("version") != VERSION
            or not isinstance(document.get("points"), list)):
        return [], False
    points = []
    for value in document["points"]:
        if isinstance(value, dict):
            point = _point(value.get("generated_at"), value.get("summary"),
                           value.get("source") if isinstance(value.get("source"), str) else "")
            if point is not None:
                points.append(point)
    return points, document.get("compacted") is True


def _legacy_points(store):
    """Only dated, explicitly retained inventories; no estimated prior values."""
    points = []

    def add(timestamp, summary, source):
        point = _point(timestamp, _json(summary), source)
        if point is not None:
            points.append(point)

    # Select aggregate JSON fields only, not the underlying manifests or results
    # that can contain scope descriptions or other operational information.
    for row in store.rows("""
        SELECT json_extract(value,'$.last_inventory_at') timestamp,
               json_extract(value,'$.last_inventory') summary
        FROM metadata WHERE key LIKE 'research:%' AND json_valid(value)
        """):
        add(row["timestamp"], row["summary"], "research")
    for row in store.rows("""
        SELECT json_extract(value,'$.generated_at') timestamp,
               json_extract(value,'$.summary') summary
        FROM metadata WHERE key='managed_inventory' AND json_valid(value)
        """):
        add(row["timestamp"], row["summary"], "managed")
    for row in store.rows("""
        SELECT json_extract(value,'$.last_checkpoint_at') timestamp,
               json_extract(value,'$.result.inventory_summary') summary
        FROM metadata WHERE key LIKE 'management_job:%' AND json_valid(value)
        """):
        add(row["timestamp"], row["summary"], "job")
    return points


def _merge(points):
    by_date = {}
    for point in points:
        if point is None:
            continue
        date = point["generated_at"]
        prior = by_date.get(date)
        # Same second/instant means a single point. Prefer an explicit inventory
        # publication to the approximate time at which a job checkpoint ended.
        # Never assemble individual counters from different snapshots.
        score = lambda p: (PRIORITY[p["source"]], sum(value is not None for value in p["summary"].values()))
        if prior is None or score(point) >= score(prior):
            by_date[date] = point
    return [by_date[date] for date in sorted(by_date)]


def _sample(points, limit):
    if len(points) <= limit:
        return points
    if limit == 1:
        return points[-1:]
    # Discrete sampling preserves both ends and only returns real observations.
    return [points[index * (len(points) - 1) // (limit - 1)] for index in range(limit)]


def _compact(points):
    if len(points) <= MAX_RETAINED_POINTS:
        return points, False
    # Leave room for new checkpoints before the next compaction. Keep the latest
    # quarter verbatim and sample older aggregates across their whole history.
    recent_count = max(1, MAX_RETAINED_POINTS // 4)
    retain = max(2, MAX_RETAINED_POINTS * 3 // 4)
    return _sample(points[:-recent_count], retain - recent_count) + points[-recent_count:], True


def record_inventory_snapshot(store, inventory):
    """Persist in the publication transaction, using bounded metadata only."""
    if not isinstance(inventory, dict):
        return
    point = _point(inventory.get("generated_at"), inventory.get("summary"), "checkpoint")
    if point is None:
        return
    with store.transaction():
        stored, compacted = _stored(store)
        # Initial migration recovers the last snapshots still present in the
        # legacy manifests BEFORE managed_inventory is overwritten.
        old = (_legacy_points(store) if not stored else stored)
        points, newly_compacted = _compact(_merge([*old, point]))
        document = {"version": VERSION, "compacted": compacted or newly_compacted, "points": points}
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (KEY, dumps(document)))


def inventory_history(store, *, limit=DEFAULT_LIMIT):
    """Return a compact, read-only chronological series of actual summaries."""
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"Nombre de points attendu : de 1 à {MAX_LIMIT}")
    stored, compacted = _stored(store)
    points = _merge([*_legacy_points(store), *stored])
    return {
        "version": VERSION,
        "available": bool(points),
        "points": _sample(points, limit),
        "total": len(points),
        "sampled": compacted or len(points) > limit,
    }
