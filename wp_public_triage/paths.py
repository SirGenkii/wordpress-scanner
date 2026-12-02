"""Bounded GET checks of published internal links, never guessed endpoints.

The selected entry is an already observed client URL. Further URLs must have a
dated HTML anchor on the same exact host (www is not silently merged). These
observations do not replace the corpus CMS or create agency/client relations.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import csv
import io
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import unquote, urljoin, urlsplit

from .collection import collect_page, normalize_url
from .exporting import atomic_write, safe_cell
from .front_analysis import FRONT_ANALYZER_VERSION, analyze_front
from .link_policy import (all_publication_proofs_are_helpers, is_protected_email_anchor,
                          prepare_link_policy_assessments, read_link_policy_assessments)
from .pipeline import RequestReservation, record_page
from .qualification import _page_for_analysis
from .refresh import _date, _recent_refusal, create_refresh
from .storage import BudgetExceeded, dumps, now, site_key
from .technology import analyze_observation


VERSION = "paths-1"
DEFAULT_PAGES_PER_SITE = 5
MAX_PAGES_PER_SITE = 20
LIMITS = {"max_sites": 10, "pages_per_site": MAX_PAGES_PER_SITE, "max_depth": 2,
          "max_gets": 200, "max_seconds": 600, "task_seconds": 20}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_INERT = {"script", "style", "template", "noscript", "textarea", "pre", "code", "blockquote"}
_EXCLUDED = re.compile(r"(?:^|/)(?:wp-admin|wp-login\.php|wp-json|xmlrpc\.php|logout|deconnexion|feed|cart|panier|checkout|paiement|account|mon-compte|search|recherche)(?:/|$)|\.(?:pdf|png|jpe?g|gif|webp|svg|ico|zip|gz|mp[34]|woff2?|css|js|xml|txt)$", re.I)


def is_utility_url(url):
    """Technical helpers and private authentication routes are outside this plan."""
    try:
        path = unquote(urlsplit(url).path).lower()
        return (path.startswith('/cdn-cgi/') or bool(re.search(
            r'(?:^|/)(?:login|signin|sign-in|auth|connexion|intranet|espace-prive)(?:/|$)', path)))
    except (ValueError, UnicodeError):
        return True


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.anchors, self.base, self.limits = [], [], None, []
        self.nodes = 0

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 20000 or len(self.stack) >= 128:
            self.limits.append("html_structure_limit")
            raise ValueError("HTML structure limit")
        attrs = {k: v for k, v in attrs if k in {"href", "hidden", "style", "rel", "class"}}
        parent = self.stack[-1] if self.stack else {}
        hidden = ("hidden" in attrs or bool(re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attrs.get("style") or "", re.I)))
        node = {"tag": tag, "skip": parent.get("skip", False) or hidden or tag in _INERT
                or (tag == 'a' and is_protected_email_anchor(attrs))}
        href = attrs.get("href")
        if href and len(href) > 4096:
            self.limits.append("href_length_limit")
        elif href and not node["skip"]:
            if tag == "base" and self.base is None:
                self.base = href
            if tag == "a" and "nofollow" not in (attrs.get("rel") or "").lower().split():
                if len(self.anchors) >= 500:
                    self.limits.append("anchor_limit")
                else:
                    line, col = self.getpos()
                    node.update(href_exact=href, locator=f"line:{line}:{col}/a@href", parts=[])
                    self.anchors.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and self.stack[-1].get("skip"):
            return
        for node in self.stack:
            if "parts" in node and len(node["parts"]) < 20:
                node["parts"].append(data[:200])


def published_links(page):
    """Pure, bounded link extraction with exact anchor and source evidence."""
    technical = analyze_observation(page)
    if technical["public_state"]["state"] != "observable":
        return {"links": [], "limits": ["source_not_observable"]}
    parser = _Links()
    text = page.get("text", "")
    if len(text) > 1024 * 1024:
        parser.limits.append("html_size_limit")
    try:
        parser.feed(text[:1024 * 1024])
        parser.close()
    except (ValueError, RecursionError):
        parser.limits.append("html_parse_limit")
    source = page.get("final_url") or page["requested_url"]
    try:
        base = urljoin(source, parser.base) if parser.base is not None else source
    except ValueError:
        return {"links": [], "limits": ["invalid_base"]}
    links, seen = [], set()
    for node in parser.anchors:
        href = node["href_exact"]
        if href.startswith("#"):
            continue
        try:
            url = normalize_url(urljoin(base, href))
            parsed = urlsplit(url)
            if (parsed.netloc != urlsplit(source).netloc or parsed.query
                    or site_key(url) != site_key(source) or is_utility_url(url) or _EXCLUDED.search(unquote(parsed.path))):
                continue
        except (ValueError, UnicodeError):
            continue
        anchor = " ".join(" ".join(node["parts"]).split())[:300]
        key = (url, href, anchor)
        if key in seen:
            continue
        seen.add(key)
        words = unicodedata.normalize("NFKD", anchor + " " + unquote(parsed.path)).encode("ascii", "ignore").decode().lower()
        role = ("home" if parsed.path == "/" else "contact" if re.search(r"contact|devis|rendez.vous", words)
                else "service" if re.search(r"service|prestation|depannage|reparation|debouch|curage|vidange|chauffage|plomberie|produit|boutique", words)
                else "legal" if re.search(r"mentions|legal|confidential|privacy|cookie", words) else "page")
        links.append({"url": url, "href_exact": href, "anchor": anchor, "role": role,
                      "locator": node["locator"], "source_url": source,
                      "source_observed_at": page.get("fetched_at"), "source_sha256": page.get("sha256")})
    return {"links": sorted(links, key=lambda link: {"home": 0, "contact": 1, "service": 2, "page": 3, "legal": 4}[link["role"]]),
            "limits": sorted(set(parser.limits))}


def _normalize_priority_urls(value):
    if not isinstance(value, (list, tuple)) or len(value) > 50:
        raise ValueError("Prévoir au plus 50 URL prioritaires")
    if any(not isinstance(url, str) or len(url) > 4096 for url in value):
        raise ValueError("URL prioritaire invalide")
    return list(dict.fromkeys(normalize_url(url) for url in value))


def create_path_check(store, parent_batch_id, site_ids, pages_per_site=DEFAULT_PAGES_PER_SITE, *, priority_urls=None):
    if type(pages_per_site) is not int or not 1 <= pages_per_site <= LIMITS["pages_per_site"]:
        raise ValueError(f"Choisir de 1 à {MAX_PAGES_PER_SITE} pages par site")
    priorities = _normalize_priority_urls(priority_urls) if priority_urls is not None else None
    with store.transaction():
        batch_id = create_refresh(store, parent_batch_id, site_ids, source="path_check")
        config = store.batch(batch_id)["config"]
        config.update(LIMITS, pages_per_site=pages_per_site, path_policy=VERSION)
        if priorities is not None:
            config["priority_urls"] = priorities
        store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch_id))
        store.db.execute("UPDATE tasks SET kind='site_page' WHERE batch_id=?", (batch_id,))
    return batch_id


def _excluded_path_site_ids(config):
    if "excluded_path_site_ids" not in config:
        return set()
    ids = config["excluded_path_site_ids"]
    if not isinstance(ids, list) or any(type(site_id) is not int or site_id < 1 for site_id in ids):
        raise ValueError("Liste d'identifiants de sites exclus invalide")
    return set(ids)


def _batch(store, batch_id):
    batch = store.batch(batch_id)
    if batch["source"] != "path_check" or batch["config"].get("path_policy") != VERSION:
        raise ValueError("Le lot n'est pas un contrôle de liens internes reconnu")
    for name, maximum in LIMITS.items():
        value = batch["config"].get(name)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Limite invalide : " + name)
    if "priority_urls" in batch["config"]:
        priorities = batch["config"]["priority_urls"]
        if _normalize_priority_urls(priorities) != priorities:
            raise ValueError("Les URL prioritaires enregistrées doivent être normalisées")
    _excluded_path_site_ids(batch["config"])
    return batch


def _filter_excluded_path_sites(store, batch):
    """Cancel only unobserved pending paths attributed exclusively to exclusions.

    A recovery analysis may reconstruct links from an already saved root. Apply
    the managed checkpoint's exclusions again before admitting those new tasks.
    Shared tasks keep running when any recorded selected site remains allowed.
    Configurations without this explicit list retain their previous policy.
    """
    config = store.batch(batch["id"])["config"]
    excluded = _excluded_path_site_ids(config)
    if not excluded:
        return 0
    allowed = {item["site_id"] for item in config["refresh_selections"]
               if type(item.get("site_id")) is int and item["site_id"] not in excluded}
    tasks = {}
    for row in store.rows("""SELECT t.id,e.evidence_json FROM tasks t
                             JOIN task_edges e ON e.task_id=t.id
                             WHERE t.batch_id=? AND t.state='pending' ORDER BY t.id,e.id""", (batch["id"],)):
        site_id = json.loads(row["evidence_json"]).get("site_id")
        if type(site_id) is int:
            tasks.setdefault(row["id"], set()).add(site_id)
    cancelled = 0
    with store.transaction():
        for task_id, sites in tasks.items():
            if sites & excluded and not sites & allowed:
                changed = store.db.execute("""UPDATE tasks SET state='skipped',error='site_excluded_before_path_check',updated_at=?
                                            WHERE id=? AND batch_id=? AND state='pending'
                                            AND NOT EXISTS(SELECT 1 FROM observations WHERE task_id=tasks.id)""",
                                           (now(), task_id, batch["id"]))
                cancelled += changed.rowcount
    return cancelled


def _selection(store, batch, task):
    edges = store.rows("SELECT evidence_json FROM task_edges WHERE task_id=? ORDER BY id", (task["id"],))
    excluded = _excluded_path_site_ids(batch["config"])
    site_ids = [json.loads(edge["evidence_json"])["site_id"] for edge in edges]
    site_id = next((site for site in site_ids if site not in excluded), site_ids[0])
    return next(row for row in batch["config"]["refresh_selections"] if row["site_id"] == site_id)


def _root_scope_alias(page, selected_site):
    """Return only a same-host www/bare root alias actually received by GET.

    This is traversal permission backed by a response, not an identity merge.
    Every hop must connect, be permanent and remain on root documents. A service
    redirect, foreign domain or merely declared canonical URL grants no scope.
    """
    if (page.get("status") != 200 or page.get("error") or page.get("external_redirect")
            or page.get("profile") != "direct" or not page.get("redirects")):
        return None
    try:
        requested = normalize_url(page["requested_url"])
        final = normalize_url(page["final_url"])
        if site_key(requested) != selected_site:
            return None
        source = urlsplit(requested)
        target = urlsplit(final)
        bare = (source.hostname or "").removeprefix("www.")
        if ((target.hostname or "").removeprefix("www.") != bare
                or source.path != "/" or source.query or target.path != "/" or target.query
                or (source.scheme, source.netloc) == (target.scheme, target.netloc)):
            return None
        previous = requested
        visited = {previous}
        for hop in page["redirects"]:
            url = normalize_url(hop["url"])
            destination = normalize_url(hop["destination"])
            parts = urlsplit(destination)
            if (hop.get("status") not in {301, 308} or url != previous
                    or parts.path != "/" or parts.query
                    or (parts.hostname or "").removeprefix("www.") != bare
                    or destination in visited):
                return None
            visited.add(destination)
            previous = destination
        return site_key(final) if previous == final else None
    except (KeyError, TypeError, ValueError, UnicodeError):
        return None


def _scope_for_task(store, selected, task, page, observation_id):
    allowed = {selected["site"]: None}
    current = _root_scope_alias(page, selected["site"])
    if current:
        allowed[current] = observation_id
    # Descendants carry an observation pointer, never an unverified host string.
    for row in store.rows("SELECT evidence_json FROM task_edges WHERE task_id=?", (task["id"],)):
        origin_id = json.loads(row["evidence_json"]).get("scope_alias_observation_id")
        if type(origin_id) is not int:
            continue
        origin = store.one("SELECT page_json FROM observations WHERE id=?", (origin_id,))
        alias = _root_scope_alias(json.loads(origin["page_json"]), selected["site"]) if origin else None
        if alias:
            allowed[alias] = origin_id
    return allowed


def _prioritize_observed_errors(store, links):
    """Prioritize an already published URL, never invent an error or endpoint."""
    urls = {link["url"] for link in links}
    if not urls:
        return links
    # Facts only: loading a history of full 1 MiB bodies is unnecessary here.
    marks = ','.join('(?)' for _ in urls)
    rows = store.rows(f"""WITH wanted(url) AS (VALUES {marks})
                           SELECT o.id,t.url,json_extract(o.page_json,'$.requested_url') requested_url,
                                  json_extract(o.page_json,'$.final_url') final_url,
                                  COALESCE(json_extract(o.page_json,'$.fetched_at'),o.observed_at) fetched_at,
                                  json_extract(o.page_json,'$.status') status,
                                  json_extract(o.page_json,'$.error') error,
                                  json_extract(o.page_json,'$.external_redirect') external_redirect
                           FROM observations o JOIN tasks t ON t.id=o.task_id
                           WHERE t.url IN (SELECT url FROM wanted) OR json_extract(o.page_json,'$.final_url') IN (SELECT url FROM wanted)
                           ORDER BY o.id DESC LIMIT 5000""", tuple(urls))
    clock = datetime.now(timezone.utc)
    latest = {}
    for row in rows:
        date = _date(row["fetched_at"])
        if (date is None or not clock - timedelta(hours=48) <= date <= clock
                or row["error"] or row["external_redirect"] or type(row["status"]) is not int):
            continue
        for url in {row["requested_url"] or row["url"], row["final_url"]} & urls:
            if url not in latest or (date, row["id"]) > latest[url][:2]:
                latest[url] = (date, row["id"], row["status"])
    errors = {url for url, (_, _, status) in latest.items() if status in {404, 410} or 500 <= status <= 599}
    # Stable sorting retains the original contact/service order within tiers.
    prioritized = []
    for link in links:
        if link["url"] in errors:
            date, observation_id, status = latest[link["url"]]
            link = {**link, "selection_reason": "recent_observed_http_error",
                    "previous_http_error_observation_id": observation_id,
                    "previous_http_error_status": status, "previous_http_error_observed_at": date.isoformat()}
        prioritized.append(link)
    return sorted(prioritized, key=lambda link: link["url"] not in errors)


def _analyze_and_queue(store, batch, task, observation_id):
    row = store.one("SELECT o.*,t.url FROM observations o JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (observation_id,))
    page = _page_for_analysis(row)
    extracted = published_links(page)
    result = {"front": analyze_front(page), "technical": analyze_observation(page), "links": extracted}
    selected = _selection(store, batch, task)
    allowed = _scope_for_task(store, selected, task, page, observation_id)
    links = []
    priorities = set(batch["config"].get("priority_urls", []))
    if task["depth"] < batch["config"]["max_depth"]:
        # This history lookup only reads observations and can take time on a
        # large corpus. Let in-flight downloads keep reserving their GETs.
        links = _prioritize_observed_errors(store, extracted["links"])
        # Explicit intent changes order within the links actually published.
        links = sorted(links, key=lambda link: link["url"] not in priorities)
    lineage = list(dict.fromkeys([*batch["config"].get("continuation_batch_ids", []), batch["id"]]))
    marks = ",".join("?" for _ in lineage)
    with store.transaction():
        for link in links:
            if link["url"] in priorities:
                link = {**link, "selection_reason": "explicit_published_recheck"}
            if link["url"] == normalize_url(page.get("final_url") or task["url"]):
                # Keep the anchor without fetching the received canonical
                # document again or spending an additional page slot.
                continue
            # No scope extension through redirects, shared hosts or subdomains.
            link_site = site_key(link["url"])
            if link_site not in allowed:
                continue
            existing = store.one("SELECT id FROM tasks WHERE batch_id=? AND kind='site_page' AND url=?", (batch["id"], link["url"]))
            if not existing and len(lineage) > 1 and store.one(
                    "SELECT id FROM tasks WHERE batch_id IN (" + marks + ") AND url=? LIMIT 1", (*lineage, link["url"])):
                continue
            total = store.one("SELECT COUNT(DISTINCT t.url) n FROM tasks t JOIN task_edges e ON e.task_id=t.id WHERE t.batch_id IN (" + marks + ") AND json_extract(e.evidence_json,'$.site_id')=?", (*lineage, selected["site_id"]))["n"]
            if not existing and total >= batch["config"]["pages_per_site"]:
                continue
            store.enqueue(batch["id"], selected["agency_id"], link["url"], "site_page", depth=task["depth"] + 1,
                          priority=10 + task["depth"], parent_task_id=task["id"],
                          evidence={"kind": "published_internal_link", "site_id": selected["site_id"],
                                    "source_observation_id": observation_id, **link,
                                    **({"scope_alias_observation_id": allowed[link_site]} if allowed[link_site] is not None else {})})
        store.db.execute("INSERT OR IGNORE INTO path_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                         (observation_id, VERSION, now(), dumps(result)))


def run_path_check(store, batch_id, collector=collect_page, progress=print, stop_after=None):
    from .collection_schedule import checkpoint_limit, scheduled_collection
    batch = _batch(store, batch_id)
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    stop_after = checkpoint_limit(stop_after)
    store.recover(batch_id)
    prepare_link_policy_assessments(store)
    helper_assessments = read_link_policy_assessments(store)
    batch = _batch(store, batch_id)
    started = time.monotonic()
    deadline = started + max(0, batch["config"]["max_seconds"] - batch["elapsed_seconds"])
    state, processed = "complete", 0
    with store.transaction():
        store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (time.time(), batch_id))
    try:
        # Recover a checkpoint after observation commit and before analysis commit.
        for row in store.rows("SELECT t.*,o.id observation_id FROM tasks t JOIN observations o ON o.task_id=t.id LEFT JOIN path_analyses a ON a.observation_id=o.id AND a.analyzer_version=? WHERE t.batch_id=? AND a.id IS NULL", (VERSION, batch_id)):
            _analyze_and_queue(store, batch, row, row["observation_id"])
        _filter_excluded_path_sites(store, batch)
        from .parallel_collection import public_concurrency, run_pending_pages
        parallel = public_concurrency(store) if collector is collect_page else 1
        use_pool = collector is collect_page and (parallel > 1 or scheduled_collection())
        if use_pool:
            def skip_helper(task):
                edges = [{'evidence': json.loads(edge['evidence_json'])} for edge in
                         store.rows('SELECT evidence_json FROM task_edges WHERE task_id=?', (task['id'],))]
                if not all_publication_proofs_are_helpers(edges, helper_assessments):
                    return False
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='skipped',error='technical_helper_not_document',updated_at=? WHERE id=?",
                                     (now(), task['id']))
                return True

            def complete_page(task, page):
                observation_id = record_page(store, task, page)
                _analyze_and_queue(store, batch, task, observation_id)
                with store.transaction():
                    store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?",
                                     (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))

            processed = run_pending_pages(store, batch, deadline=deadline, progress=progress,
                                          cached_page=lambda task: _recent_refusal(store, task["url"]),
                                          completed=complete_page, concurrency=parallel,
                                          stop_after=stop_after, should_skip=skip_helper,
                                          before_select=lambda: _filter_excluded_path_sites(store, batch))
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
        while not use_pool:
            _filter_excluded_path_sites(store, batch)
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if not task:
                break
            edges = [{'evidence': json.loads(edge['evidence_json'])} for edge in
                     store.rows('SELECT evidence_json FROM task_edges WHERE task_id=?', (task['id'],))]
            if all_publication_proofs_are_helpers(edges, helper_assessments):
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='skipped',error='technical_helper_not_document',updated_at=? WHERE id=?",
                                     (now(), task['id']))
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BudgetExceeded("Durée totale du contrôle atteinte")
            page = _recent_refusal(store, task["url"])
            count = store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and count >= batch["config"]["max_gets"]:
                raise BudgetExceeded("Budget GET du contrôle atteint")
            with store.transaction():
                if task["attempts"] >= 2:
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?", (now(), task["id"]))
                    continue
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress(f"[{batch_id}] lien interne {task['url']}")
            if page is None:
                page = collector(task["url"], seconds=min(batch["config"]["task_seconds"], remaining),
                                 max_requests=min(18, batch["config"]["max_gets"] - count),
                                 before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]))
            observation_id = record_page(store, task, page)
            _analyze_and_queue(store, batch, task, observation_id)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
                break
    except BudgetExceeded as error:
        state = "limited"
        progress(str(error))
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    return path_report(store, batch_id)


def path_report(store, batch_id):
    """Read stored facts only, even with expired raw HTML or a read-only Store."""
    batch = _batch(store, batch_id)
    pages = []
    for row in store.rows("SELECT t.*,o.id observation_id,o.observed_at,o.page_json,a.result_json FROM tasks t LEFT JOIN observations o ON o.task_id=t.id LEFT JOIN path_analyses a ON a.observation_id=o.id AND a.analyzer_version=? WHERE t.batch_id=? ORDER BY t.id", (VERSION, batch_id)):
        page = json.loads(row["page_json"]) if row["page_json"] else {}
        result = json.loads(row["result_json"]) if row["result_json"] else {}
        original_front_version = result.get("front", {}).get("analyzer_version")
        current_front = store.one("SELECT id,result_json FROM front_analyses WHERE observation_id=? AND analyzer_version=?",
                                  (row["observation_id"], FRONT_ANALYZER_VERSION)) if row["observation_id"] is not None else None
        if current_front:
            # Projection only: never rewrite the historical combined analysis.
            result["front"] = json.loads(current_front["result_json"])
        edges = [{**edge, "evidence": json.loads(edge["evidence_json"])} for edge in store.rows("SELECT id,parent_task_id,evidence_json FROM task_edges WHERE task_id=? ORDER BY id", (row["id"],))]
        for edge in edges:
            edge.pop("evidence_json")
        pages.append({"task_id": row["id"], "site_id": _selection(store, batch, row)["site_id"],
                      "url": row["url"], "final_url": page.get("final_url"), "state": row["state"],
                      "observation_id": row["observation_id"], "observed_at": row["observed_at"],
                      "status": page.get("status"), "sha256": page.get("sha256"), "error": page.get("error"),
                      "reused_observation_id": page.get("reused_observation_id"), "edges": edges,
                      "front_analysis_id": current_front["id"] if current_front else None,
                      "original_front_version": original_front_version,
                      "result": result, "triage": result.get("front", {}).get("triage", {"state": "unknown"})})
    alerts = [page for page in pages if page["triage"]["state"] == "needs_review"]
    return {"version": VERSION, "generated_at": now(), "batch_id": batch_id, "state": batch["state"],
            "elapsed_seconds": batch["elapsed_seconds"], "limits": {k: batch["config"][k] for k in LIMITS},
            "selections": batch["config"]["refresh_selections"], "pages": pages,
            "summary": {"sites": len(batch["config"]["refresh_selections"]), "pages": len(pages),
                        "observed_pages": sum(page["observation_id"] is not None for page in pages),
                        "triage": dict(Counter(page["triage"]["state"] for page in pages)),
                        "alert_sites": len({page["site_id"] for page in alerts}),
                        "http_gets": store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch_id,))["n"],
                        "api_calls": store.one("SELECT COUNT(*) n FROM api_calls WHERE batch_id=?", (batch_id,))["n"]},
            "limitations": [f"Au plus {batch['config']['pages_per_site']} pages par site et {batch['config']['max_depth']} niveaux de liens, accueil non deviné ; contrôle non exhaustif.",
                            "Liens sans query, même origine exacte uniquement ; nofollow, actions, fichiers et zones privées exclus.",
                            "no_signal décrit seulement les règles HTML ; interactions, formulaires et rendu non vérifiés.",
                            "Une panne d'URL ne démontre pas une panne du site entier ou un piratage ; cause inconnue."]}


def export_path_report(store, batch_id, output):
    report = path_report(store, batch_id)
    output = Path(output)
    atomic_write(output / "paths.json", json.dumps(report, ensure_ascii=False, indent=2))
    stream = io.StringIO(newline="")
    fields = ["site_id", "url", "status", "triage", "observed_at", "observation_id", "sha256", "source_urls", "anchors", "findings"]
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    cards = []
    for page in sorted(report["pages"], key=lambda p: (p["triage"]["state"] != "needs_review", p["site_id"], p["task_id"])):
        evidence = [edge["evidence"] for edge in page["edges"] if edge["evidence"].get("kind") == "published_internal_link"]
        front = page["result"].get("front", {})
        row = {k: page[k] for k in fields if k in page}
        row.update(triage=page["triage"]["state"], source_urls=" | ".join(dict.fromkeys(e["source_url"] for e in evidence)),
                   anchors=" | ".join(dict.fromkeys(e["anchor"] for e in evidence)),
                   findings=" | ".join(f["code"] for f in front.get("findings", [])))
        writer.writerow({k: safe_cell(v) for k, v in row.items()})
        source = "<br>".join(escape(e["source_url"]) + " — " + escape(e["anchor"]) for e in evidence) or "URL cliente déjà observée, provenance dans paths.json"
        findings = " ".join(escape(f["summary"]) for f in front.get("findings", []))
        message = ("Page non observée ; consulter l'état et les limites du lot." if page["observation_id"] is None
                   else "Couverture insuffisante ; aucun verdict sur le fonctionnement." if page["triage"]["state"] == "unknown"
                   else "Aucun signal des règles bornées ; fonctionnement complet non vérifié.")
        cards.append(f'<article class="{escape(page["triage"]["state"])}"><h2>{escape(page["url"])}</h2><p>Site {page["site_id"]} · HTTP {page["status"]} · {escape(page["triage"]["state"])} · {escape(str(page["observed_at"]))}</p><p>{findings or escape(str(page["error"] or message))}</p><p>Publié depuis : {source}</p><small>Observation {page["observation_id"]} · SHA256 {escape(str(page["sha256"]))}</small></article>')
    body = '<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Contrôle des liens internes</title><style>body{font:16px system-ui;max-width:1050px;margin:32px auto;padding:0 18px;color:#193347;background:#f4f7f9}article{background:white;border-left:5px solid #b8cbd6;padding:18px;margin:16px 0;overflow-wrap:anywhere}.needs_review{border-color:#d87829}h2{font-size:18px}small{color:#456}p{line-height:1.5}</style><h1>Liens internes : preuves et anomalies</h1>'
    body += '<p>Lot ' + escape(batch_id) + ' · ' + escape(report["state"]) + ' · ' + escape(json.dumps(report["summary"], ensure_ascii=False)) + '</p>'
    body += '<p>' + ' '.join(escape(s) for s in report["limitations"]) + '</p>' + ''.join(cards) + '</html>'
    atomic_write(output / "index.html", body)
    atomic_write(output / "paths.csv", stream.getvalue())
    return {"output": str(output), "summary": report["summary"], "state": report["state"]}


def attach_paths(store, state):
    """Latest explicit check per site, preserving URL-level dates and evidence."""
    latest = {}
    for row in store.rows("SELECT id,config_json FROM batches WHERE source='path_check' ORDER BY rowid"):
        for selected in json.loads(row["config_json"]).get("refresh_selections", []):
            latest[selected["site_id"]] = row["id"]
    reports = {}
    for site in state.get("sites", []):
        batch_id = latest.get(site["site_id"])
        if not batch_id:
            continue
        if batch_id not in reports:
            reports[batch_id] = path_report(store, batch_id)
        report = reports[batch_id]
        pages = [page for page in report["pages"] if page["site_id"] == site["site_id"]]
        states = {page["triage"]["state"] for page in pages}
        triage = "needs_review" if "needs_review" in states else "unknown" if "unknown" in states or not states else "no_signal"
        site["paths"] = {"batch_id": batch_id, "state": report["state"], "triage": {"state": triage},
                         "pages": pages, "limits": report["limits"], "limitations": report["limitations"]}
    return state
