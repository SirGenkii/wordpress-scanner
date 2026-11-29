"""Small, explicit pilot: cached listing → designated business website.

Only minimal public link facts are frozen. No provider, external source crawl,
agency relationship or CMS inference is involved. Children share fixed portions
of the 30 GET / 120 active-second envelope; resuming never creates replacement
children. This is a bounded import, not approval of recurring directory crawling.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit

from .collection import collect_page, host_key, normalize_url
from .references import _Document, _ParsingLimit, _clean, _fold, MAX_HTML_CHARS
from .storage import Store, dumps, fingerprint, now, site_key


VERSION = "public-business-links-1"
PREFIX = VERSION + ":"
SOURCE = "published_business_website"
MAX_SOURCES = MAX_DESTINATIONS = 3
MAX_GETS, MAX_SECONDS = 30, 120
_LABEL = re.compile(r"^(?:website|site (?:web|internet|officiel)|visiter le site)$")


def _date(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else None
    except (ValueError, TypeError):
        return None


def _document(page):
    text = page.get("text")
    if not isinstance(text, str) or len(text) > MAX_HTML_CHARS:
        raise ValueError("Corps source incomplet ou trop grand")
    doc = _Document()
    try:
        doc.feed(text)
        doc.close()
    except (_ParsingLimit, RecursionError) as error:
        raise ValueError("Source limitée par le parseur") from error
    doc.finish()
    if doc.limits:
        raise ValueError("Source limitée par le parseur")
    for node in doc.nodes:
        if node.tag == "meta" and node.attrs.get("name", "").lower() in {"robots", "wp-public-triage", "googlebot"}:
            if set(re.split(r"[\s,]+", node.attrs.get("content", "").lower())) & {"nofollow", "none"}:
                raise ValueError("La source interdit le suivi des liens")
    return doc


def _chrome(node, *, headers=True):
    ancestors = list(node.ancestors())
    return any(n.tag in {"footer", "nav", "aside", "form", "blockquote", "pre", "code"}
               or n.attrs.get("role") in {"navigation", "contentinfo", "banner"}
               or re.search(r"(?:^|[\s_-])(?:ads?|advertisement|publicite|sponsors?|partners?|partenaires?)(?:$|[\s_-])", n.semantic)
               or (headers and n.tag == "header" and not any(a.tag == "main" for a in n.ancestors()))
               for n in ancestors)


def _source_links(store, observation_id):
    row = store.one("""SELECT o.*,t.url,t.batch_id,t.kind FROM observations o
                       JOIN tasks t ON t.id=o.task_id WHERE o.id=?""", (observation_id,))
    if row is None:
        raise ValueError("Observation source inconnue")
    batch = store.batch(row["batch_id"])
    if batch["source"] != "business" or batch["config"].get("direct_discovery_kind") == VERSION:
        raise ValueError("Source métier existante requise, sans chaîne d'import")
    page = json.loads(row["page_json"])
    extraction = json.loads(row["extraction_json"])
    clock = datetime.now(timezone.utc)
    observed, expires = _date(row["observed_at"]), _date(row["raw_expires_at"])
    if (not observed or not expires or not observed <= clock < expires
            or page.get("fetched_at") != row["observed_at"]
            or page.get("status") != 200 or page.get("profile") != "direct"
            or any(page.get(k) for k in ("error", "truncated", "compressed", "raw_expired", "external_redirect"))
            or extraction.get("coverage", {}).get("limits_reached")
            or extraction.get("coverage", {}).get("challenge")):
        raise ValueError("Observation source partielle, expirée ou refusée")
    source_url = normalize_url(page.get("final_url", ""))
    if normalize_url(page.get("requested_url", "")) != normalize_url(row["url"]):
        raise ValueError("URL source incohérente")
    content_type = str(page.get("content_type") or "")
    if content_type.lower().split(";", 1)[0].strip() not in {"text/html", "application/xhtml+xml"}:
        raise ValueError("Une source HTML complète est requise")
    charset = re.search(r"charset\s*=\s*[\"']?([\w-]+)", content_type, re.I)
    try:
        digest = hashlib.sha256(page["text"].encode(charset.group(1) if charset else "utf-8", errors="strict")).hexdigest()
    except (LookupError, UnicodeError, KeyError, AttributeError) as error:
        raise ValueError("Empreinte du corps source non vérifiable") from error
    if digest != page.get("sha256"):
        raise ValueError("Empreinte du corps source incohérente")
    doc = _document(page)
    headings = [n.text for n in doc.nodes if n.tag == "h1" and not n.hidden and not _chrome(n, headers=False) and n.text]
    if len(headings) != 1:
        raise ValueError("Fiche nommée unique non démontrée")
    links = []
    for anchor in doc.anchors:
        if anchor.hidden or _chrome(anchor) or "nofollow" in anchor.attrs.get("rel", "").lower().split():
            continue
        label = _LABEL.fullmatch(_fold(anchor.text))
        parents = list(anchor.ancestors())[1:4]
        # Some official profiles label a plain URL in its small address row.
        labelled_row = next((n for n in parents if len(n.text) <= 500
                             and re.match(r"^site (?:internet|web)\b", _fold(n.text))), None)
        if not label and labelled_row is None:
            continue
        if labelled_row is None and not any(n.tag == "address" or re.search(r"\b(?:contact\w*|coordonnees|adresse|address)\b", _fold(n.text)) for n in parents):
            continue
        href = anchor.attrs.get("href", "")
        try:
            url = normalize_url(urljoin(source_url, href))
        except (ValueError, UnicodeError):
            continue
        from .business import business_selection
        if (host_key(url) == host_key(source_url) or urlsplit(url).query
                or business_selection({"url": url, "title": headings[0]}) != "business_candidate"):
            continue
        context = next((n.text for n in parents if 30 <= len(n.text) <= 1000), anchor.text)
        links.append({"source_observation_id": observation_id, "source_task_id": row["task_id"],
                      "source_batch_id": row["batch_id"], "source_url": source_url,
                      "source_observed_at": row["observed_at"], "source_sha256": digest,
                      "url": url, "href_exact": href, "anchor": anchor.text,
                      "locator": anchor.locator, "context": _clean(context, 1000),
                      "listed_business_name": headings[0], "city": batch["city"],
                      "activity": batch["config"]["activity"]})
    if not links or len({site_key(link["url"]) for link in links}) != 1:
        raise ValueError("Destination officielle unique non démontrée")
    return links


def audit_public_business_links(store, observation_ids):
    """Validate existing bodies without any write, DNS lookup or request."""
    if (not isinstance(observation_ids, (list, tuple)) or not 1 <= len(observation_ids) <= MAX_SOURCES
            or any(type(i) is not int or i < 1 for i in observation_ids)
            or len(set(observation_ids)) != len(observation_ids)):
        raise ValueError("Une à trois observations sources distinctes sont requises")
    links = [link for oid in sorted(observation_ids) for link in _source_links(store, oid)]
    if len({site_key(link["url"]) for link in links}) > MAX_DESTINATIONS:
        raise ValueError("Trois destinations au plus")
    return links


def _equivalent_keys(store, url):
    """Only demonstrated permanent root aliases, including a not-yet-stored end."""
    keys = {site_key(url)}
    edges = []
    for row in store.rows("SELECT url,destination FROM aliases WHERE status IN (301,308)"):
        a, b = urlsplit(row["url"]), urlsplit(row["destination"])
        if (a.path not in {"", "/"} or b.path not in {"", "/"} or a.query or b.query
                or host_key(row["url"]) != host_key(row["destination"])):
            continue
        edges.append((site_key(row["url"]), site_key(row["destination"])))
    changed = True
    while changed:
        changed = False
        for a, b in edges:
            if (a in keys or b in keys) and not {a, b} <= keys:
                keys.update((a, b)); changed = True
    return keys


def _equivalent_sites(store, url):
    keys = _equivalent_keys(store, url)
    return [r for r in store.rows("SELECT id,identity_key FROM sites ORDER BY id") if r["identity_key"] in keys]


def _safe_fetch_url(store, url):
    """A recorded identity alias is not permission to change TLS or URL scope."""
    original = current = normalize_url(url)
    seen = {current}
    for _ in range(4):
        possible = set()
        for row in store.rows("SELECT url,destination FROM aliases WHERE status IN (301,308)"):
            a, b = urlsplit(row["url"]), urlsplit(row["destination"])
            if (normalize_url(row["url"]) != current or a.path not in {"", "/"} or b.path not in {"", "/"}
                    or a.query or b.query or host_key(row["url"]) != host_key(row["destination"])
                    or (a.scheme == "https" and b.scheme != "https")):
                continue
            possible.add(normalize_url(row["destination"]))
        if not possible: return current
        if len(possible) != 1: return original
        current = possible.pop()
        if current in seen: return original
        seen.add(current)
    return original


def cached_public_business_page(store, task, config):
    """Keep refusals on proven aliases; never borrow their successful HTML."""
    from .pipeline import _cached_page
    from .refresh import _recent_refusal
    parsed = urlsplit(task["url"])
    refused = []
    for key in _equivalent_keys(store, task["url"]):
        url = key + parsed.path
        candidate = _recent_refusal(store, url) or _cached_page(store, {**task, "url": url}, config)
        if candidate and (candidate.get("error") or candidate.get("status") in {401, 403, 407, 429, 451} or candidate.get("challenge")):
            refused.append(candidate)
    if refused:
        page = max(refused, key=lambda p: (_date(p.get("fetched_at")) or datetime.max.replace(tzinfo=timezone.utc), p.get("reused_observation_id", 0)))
        return {**page, "alias_refusal_for_url": task["url"],
                "alias_refusal_source_url": page.get("requested_url") or page.get("final_url")}
    return _cached_page(store, task, config)


def latest_context_review(store, url, config):
    ids = {r["id"] for r in _equivalent_sites(store, url)}
    return next((r for r in store.rows("""SELECT v.*,t.site_id FROM business_reviews v
                JOIN business_targets t ON t.id=v.target_id JOIN batches b ON b.id=t.batch_id
                WHERE lower(b.city)=lower(?) AND lower(json_extract(b.config_json,'$.activity'))=lower(?)
                ORDER BY v.id DESC""", (config["city"], config["activity"])) if r["site_id"] in ids), None)


def source_context_allowed(store, link):
    review = latest_context_review(store, link["source_url"], link)
    return not review or review["decision"] != "rejected"


def destination_sources_allowed(store, batch_id, item):
    destination = site_key(item["import_fetch_url"])
    for row in store.rows("SELECT data_json FROM discoveries WHERE batch_id=?", (batch_id,)):
        other = json.loads(row["data_json"])
        if site_key(other["import_fetch_url"]) == destination and source_context_allowed(store, other["public_business_link"]):
            return True
    return False


def cancel_rejected_pending(store, batch_id):
    config = store.batch(batch_id)["config"]
    with store.transaction():
        for task in store.rows("""SELECT t.*,s.identity_key FROM tasks t JOIN organizations o ON o.id=t.agency_id
                              JOIN sites s ON s.id=o.site_id WHERE t.batch_id=? AND t.state='pending'""", (batch_id,)):
            review = latest_context_review(store, task["identity_key"], config)
            sources = [json.loads(r["data_json"])["public_business_link"] for r in store.rows("""
                SELECT DISTINCT d.data_json FROM discoveries d JOIN task_edges e ON e.discovery_id=d.id
                JOIN tasks t ON t.id=e.task_id WHERE t.batch_id=? AND t.agency_id=?
            """, (batch_id, task["agency_id"]))]
            rejected_destination = review and review["decision"] == "rejected"
            if rejected_destination or not any(source_context_allowed(store, link) for link in sources):
                store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?",
                                 ("Exclusion humaine du même site, métier et ville (revue %s)" % review["id"] if rejected_destination
                                  else "Profils sources exclus par revue humaine pour ce métier et cette ville", now(), task["id"]))


@dataclass(frozen=True)
class PublicBusinessReservation:
    """Recheck human/source permission at every HTTP reservation, before DNS."""
    db_path: str
    batch_id: str
    task_id: int

    def __call__(self, url):
        with Store(self.db_path) as store:
            def check_permission():
                validate_child(store, self.batch_id)
                task = store.one("""SELECT t.*,s.identity_key FROM tasks t JOIN organizations o ON o.id=t.agency_id
                                  JOIN sites s ON s.id=o.site_id WHERE t.id=? AND t.batch_id=?""", (self.task_id, self.batch_id))
                if urlsplit(task["url"]).scheme == "https" and urlsplit(normalize_url(url)).scheme != "https":
                    raise ValueError("Redirection HTTPS vers HTTP interdite pour cette destination publiée")
                config = store.batch(self.batch_id)["config"]
                review = latest_context_review(store, task["identity_key"], config)
                items = [json.loads(r["data_json"]) for r in store.rows("""SELECT DISTINCT d.data_json FROM discoveries d
                         JOIN task_edges e ON e.discovery_id=d.id JOIN tasks t ON t.id=e.task_id
                         WHERE t.batch_id=? AND t.agency_id=?""", (self.batch_id, task["agency_id"]))]
                if ((review and review["decision"] == "rejected")
                        or not any(source_context_allowed(store, item["public_business_link"]) for item in items)):
                    raise ValueError("Visite exclue par revue humaine du site ou de ses profils sources")
            check_permission()
            store.reserve_get(self.batch_id, self.task_id, url)
            # reserve_get may wait for a persisted crawl delay. Keep the review
            # writable during that wait and check it again immediately before DNS.
            check_permission()


def qualification_link_allowed(page, url):
    try:
        doc = _document(page)
    except ValueError:
        return False
    return any(not a.hidden and "nofollow" not in a.attrs.get("rel", "").lower().split()
               and urljoin(page["final_url"], a.attrs.get("href", "")) == url for a in doc.anchors)


def _manifest(store, manifest_id):
    if not isinstance(manifest_id, str) or not re.fullmatch(r"[a-f0-9]{24}", manifest_id):
        raise ValueError("Identifiant de manifeste invalide")
    row = store.one("SELECT value FROM metadata WHERE key=?", (PREFIX + manifest_id,))
    if row is None:
        raise ValueError("Manifeste inconnu")
    return json.loads(row["value"])


def validate_child_structure(config):
    """Read views need a shape, never permission to fetch or surviving raw HTML."""
    if (config.get("direct_discovery_kind") != VERSION or config.get("queries") != []
            or not isinstance(config.get("public_business_links_id"), str)
            or not re.fullmatch(r"[a-f0-9]{24}", config["public_business_links_id"])):
        raise ValueError("Configuration d'import métier invalide")


def validate_child(store, batch_id, *, sources=True):
    batch = store.batch(batch_id); config = batch["config"]
    manifest = _manifest(store, config.get("public_business_links_id"))
    child = next((c for c in manifest["children"] if c["batch_id"] == batch_id), None)
    if (manifest.get("version") != VERSION or child is None or child["config_sha256"] != fingerprint(config)
            or config.get("queries") != [] or config.get("direct_discovery_kind") != VERSION
            or store.one("SELECT id FROM api_calls WHERE batch_id=? LIMIT 1", (batch_id,))):
        raise ValueError("Import métier non enregistré ou configuration modifiée")
    if sources and audit_public_business_links(store, manifest["source_observation_ids"]) != manifest["links"]:
        raise ValueError("Preuves du manifeste incohérentes")
    expected = [x for x in manifest["discoveries"] if x["batch_id"] == batch_id]
    rows = store.rows("SELECT id,source,api_call_id,observed_at,data_json FROM discoveries WHERE batch_id=? ORDER BY id", (batch_id,))
    if rows != [{k: x[k] for k in ("id", "source", "api_call_id", "observed_at", "data_json")} for x in expected]:
        raise ValueError("Découvertes de l'import modifiées")
    return manifest


def child_read_state(store, batch_id):
    """Expose unusable/rejected provenance without hiding historical evidence."""
    try:
        manifest = validate_child(store, batch_id)
        config = store.batch(batch_id)["config"]
        entries = [link for link in manifest["links"] if link["city"] == config["city"] and link["activity"] == config["activity"]]
        allowed = [link for link in entries if source_context_allowed(store, link)
                   and not ((review := latest_context_review(store, link["url"], link)) and review["decision"] == "rejected")]
        return {"state": "available" if allowed else "excluded_by_human_review", "network_eligible": bool(allowed),
                "manifest_id": manifest["id"]}
    except (ValueError, KeyError, TypeError) as error:
        return {"state": "unknown", "network_eligible": False, "reason": str(error),
                "manifest_id": store.batch(batch_id)["config"].get("public_business_links_id")}


def create_public_business_links(store, observation_ids):
    """Create only. Repeating the same proof set resumes the same fixed children."""
    from .business import business_configuration
    links = audit_public_business_links(store, observation_ids)
    manifest_id = fingerprint(VERSION, links)[:24]
    if store.one("SELECT value FROM metadata WHERE key=?", (PREFIX + manifest_id,)):
        manifest = _manifest(store, manifest_id)
        for child in manifest["children"]: validate_child(store, child["batch_id"])
        return manifest
    grouped = defaultdict(list)
    for link in links: grouped[(link["city"], link["activity"])].append(link)
    from .business import SELECTOR_VERSION, business_selection
    source_verdicts = []
    for link in links:
        rows = store.rows("SELECT d.id,d.data_json FROM discoveries d JOIN task_edges e ON e.discovery_id=d.id WHERE e.task_id=? ORDER BY d.id", (link["source_task_id"],))
        source_verdicts.append({"source_observation_id": link["source_observation_id"],
                                "selector_version": SELECTOR_VERSION,
                                "automatic_selections": [{"discovery_id": row["id"], "selection": business_selection(json.loads(row["data_json"]))} for row in rows]})
    manifest = {"id": manifest_id, "version": VERSION, "created_at": now(),
                "source_observation_ids": sorted(observation_ids), "links": links, "children": [], "discoveries": [],
                "source_automatic_verdicts_at_creation": source_verdicts,
                "bounds": {"max_sources": 3, "max_destinations": 3, "max_gets": MAX_GETS,
                           "max_seconds": MAX_SECONDS, "max_external_hops": 1, "max_business_depth": 1},
                "meaning": "Exact public website designation only; destination identity, location and CMS remain unverified."}
    with store.transaction():
        for (city, activity), entries in sorted(grouped.items()):
            config = {**business_configuration(city, activity), "queries": [], "direct_discovery_kind": VERSION,
                      "public_business_links_id": manifest_id, "max_businesses": 3, "max_business_pages": 2,
                      "max_gets": MAX_GETS // len(grouped), "max_seconds": MAX_SECONDS // len(grouped), "task_seconds": 20}
            batch_id = store.create_batch(config, source="business")
            manifest["children"].append({"batch_id": batch_id, "city": city, "activity": activity,
                                         "config_sha256": fingerprint(config)})
            for link in entries:
                fetch_url = _safe_fetch_url(store, link["url"])
                item = {"url": link["url"], "title": link["listed_business_name"], "import_fetch_url": fetch_url,
                        "public_business_link": link, "source_kind": VERSION}
                discovery_id = store.add_discovery(batch_id, SOURCE, "source-observation:" + str(link["source_observation_id"]),
                                                   item, observed_at=link["source_observed_at"])
                saved = store.one("SELECT id,source,api_call_id,observed_at,data_json FROM discoveries WHERE id=?", (discovery_id,))
                if not any(x["id"] == discovery_id for x in manifest["discoveries"]):
                    manifest["discoveries"].append({"batch_id": batch_id, **saved})
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", (PREFIX + manifest_id, dumps(manifest)))
    return manifest


def public_business_links_report(store, manifest_id):
    from .business import business_report
    manifest = _manifest(store, manifest_id)
    children = [{**c, "state": store.batch(c["batch_id"])["state"],
                 "business": business_report(store, c["batch_id"])} for c in manifest["children"]]
    rejections = [{"url": link["url"], "review": latest_context_review(store, link["url"], link)}
                  for link in manifest["links"]]
    source_reviews = [{"source_observation_id": link["source_observation_id"], "source_url": link["source_url"],
                       "review": latest_context_review(store, link["source_url"], link),
                       "allows_destination_visit": source_context_allowed(store, link)} for link in manifest["links"]]
    states = {c["state"] for c in children}
    state = "complete" if states == {"complete"} else next((s for s in ("running", "interrupted", "limited", "paused", "pending") if s in states), "unknown")
    return {**manifest, "state": state, "children": children, "context_reviews": rejections, "source_context_reviews": source_reviews,
            "api_policy": "none", "api_calls": sum(store.one("SELECT count(*) n FROM api_calls WHERE batch_id=?", (c["batch_id"],))["n"] for c in children),
            "http_gets": sum(store.one("SELECT count(*) n FROM http_calls WHERE batch_id=?", (c["batch_id"],))["n"] for c in children),
            "elapsed_seconds": sum(store.batch(c["batch_id"])["elapsed_seconds"] for c in children)}


def run_public_business_child(store, batch_id, *, collector=collect_page, progress=print, stop_after=None):
    """Resume a selected business child with the same proof gates and envelope."""
    from .business import run_business
    manifest = validate_child(store, batch_id)
    result = run_business(store, batch_id, client=None, collector=collector, progress=progress, stop_after=stop_after)
    return {**result, "public_business_links": public_business_links_report(store, manifest["id"])}


def run_public_business_links(store, manifest_id, *, collector=collect_page, progress=print, stop_after=None):
    from .business import run_business
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    manifest = _manifest(store, manifest_id)
    for child in manifest["children"]: validate_child(store, child["batch_id"])
    processed = 0
    for child in manifest["children"]:
        bid = child["batch_id"]
        if store.batch(bid)["state"] == "complete": continue
        before = store.one("SELECT count(*) n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (bid,))["n"]
        run_business(store, bid, collector=collector, progress=progress,
                     stop_after=None if stop_after is None else stop_after - processed)
        after = store.one("SELECT count(*) n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (bid,))["n"]
        processed += after - before
        if stop_after is not None and processed >= stop_after: break
    return public_business_links_report(store, manifest_id)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Pilote explicite de sites officiels publiés dans des fiches déjà en cache")
    parser.add_argument("--db", required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--sources", type=int, nargs="+")
    selection.add_argument("--resume", metavar="MANIFEST")
    parser.add_argument("--create-only", action="store_true")
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args(argv)
    from .cli import runner_lock
    with runner_lock(args.db), Store(args.db) as store:
        manifest = create_public_business_links(store, args.sources) if args.sources else _manifest(store, args.resume)
        report = public_business_links_report(store, manifest["id"]) if args.create_only else run_public_business_links(store, manifest["id"], stop_after=args.stop_after)
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
