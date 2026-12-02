"""Discover public error messages through fixed search queries, then verify GET.

Search snippets are candidate provenance only. Results use the direct-business
tables with identity/activity unknown until observed, never agency relationships.
Tutorials/forums are excluded twice: provider result context and received page.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import re
import time
from urllib.parse import unquote, urlsplit

from .business import (_business_batch, _record_business_page, business_configuration,
                       business_report, business_selection, parsed_host)
from .collection import collect_page, normalize_url
from .dataforseo import DataForSEOClient, FIXED_FR_PRESET, FIXED_FR_QUERY, ProviderError, load_credentials, standard_search_cost
from .front import analyze_front_batch
from .pipeline import AccountRateDeferred, RequestReservation, _cached_page, discover_agencies, record_page
from .qualification import _page_for_analysis, qualify_batch
from .refresh import _recent_refusal
from .storage import DEFAULT_CAMPAIGN_API_CALLS, BudgetExceeded, Store, dumps, microusd, now, site_key
from .technology import analyze_observation


VERSION = "public-error-search-1"
SELECTOR_VERSION = "public-error-selection-2"
_SUFFIX = ' France -wordpress.org -stackoverflow.com -github.com -forum -tutoriel -documentation'
_DIAGNOSTIC_EXCLUSIONS = (' -wordpress.org -wordpress.com -stackoverflow.com -stackexchange.com -github.com'
                          ' -forum -tutoriel -documentation -tutorial -support -guide -"how to" -"comment corriger"')
QUERIES = {
    "critical_fr": '("Il y a eu une erreur critique sur ce site" OR "Une erreur critique est survenue sur ce site")' + _SUFFIX,
    "database_en": '"Error establishing a database connection"' + _SUFFIX,
    "fatal_wp": '"Fatal error" "wp-content"' + _SUFFIX,
    "warning_wp": '"Warning" "wp-content" "on line"' + _DIAGNOSTIC_EXCLUSIONS,
    "critical_en": '"There has been a critical error on this website"' + _DIAGNOSTIC_EXCLUSIONS,
    "undefined_key_wp": '"Undefined array key" "wp-content"',
    "undefined_key_fr": FIXED_FR_QUERY,
    "undefined_variable_wp": '"Undefined variable" "wp-content"' + _DIAGNOSTIC_EXCLUSIONS,
    "array_offset_wp": '"Trying to access array offset" "wp-content"' + _DIAGNOSTIC_EXCLUSIONS,
    "open_stream_wp": '"Warning" "failed to open stream" "wp-content"' + _DIAGNOSTIC_EXCLUSIONS,
}
_LITERAL_QUERY_KEYS = {"undefined_key_wp", FIXED_FR_PRESET, "undefined_variable_wp", "array_offset_wp", "open_stream_wp"}
_PUBLISHERS = {"wordpress.org", "wordpress.com", "stackoverflow.com", "stackexchange.com", "github.com", "wikipedia.org", "developer.mozilla.org"}
_EDITORIAL_PATH = re.compile(r"(?:^|/)(?:blogs?|articles?|guides?|tutoriels?|forums?|support|docs?|documentation|questions?|answers?)(?:/|$)", re.I)
_EDITORIAL_TITLE = re.compile(r"^\s*(?:comment\b|how\s+to\b|guide\b|tutoriel\b|r[ée]soudre\b|corriger\b|r[ée]parer\b)|\b(?:forum|support WordPress|tutoriel|tutorial)\b", re.I)
_TECHNICAL_PATH = re.compile(r"(?:^|/)(?:wp-admin|wp-json|wp-content|wp-includes|wp-login\.php|xmlrpc\.php)(?:/|$)", re.I)
_LOG_PATH = re.compile(r"(?:^|/)(?:error_log|debug\.log)(?:/|$)|\.log$", re.I)
# Match the file extensions excluded from public path checks, plus AVIF/logs.
# PHP itself stays eligible: /index.php can be an ordinary public document.
_NON_HTML_FILE = re.compile(r"\.(?:pdf|png|jpe?g|gif|webp|avif|svg|ico|zip|gz|mp[34]|woff2?|css|js|xml|txt)$", re.I)


def error_search_configuration(query_key="critical_fr", *, max_api_calls=DEFAULT_CAMPAIGN_API_CALLS):
    if query_key not in QUERIES:
        raise ValueError("Choisir une requête d'erreur publique fixe : " + ", ".join(QUERIES))
    config = business_configuration(city="France", activity="activité à qualifier", max_api_calls=max_api_calls)
    return {**config, "queries": [QUERIES[query_key]], "direct_discovery_kind": VERSION,
            "error_query_key": query_key, "error_selector_version": SELECTOR_VERSION,
            **({"append_city": False} if query_key in _LITERAL_QUERY_KEYS else {}),
            **({"search_preset": FIXED_FR_PRESET} if query_key == FIXED_FR_PRESET else {}),
            "geography_policy": "search_scope_not_observed_location", "max_business_pages": 2}


def error_search_cost_microusd(query_key):
    if query_key not in QUERIES:
        raise ValueError("Requête publique d'erreur non reconnue")
    return microusd(standard_search_cost(FIXED_FR_PRESET if query_key == FIXED_FR_PRESET else None))


def create_error_search(store, query_key="critical_fr", *, new=False, max_api_calls=DEFAULT_CAMPAIGN_API_CALLS):
    config = error_search_configuration(query_key, max_api_calls=max_api_calls)
    if not new:
        existing = store.one("SELECT id FROM batches WHERE source='business' AND json_extract(config_json,'$.direct_discovery_kind')=? AND json_extract(config_json,'$.error_query_key')=? ORDER BY rowid DESC LIMIT 1", (VERSION, query_key))
        if existing:
            return existing["id"]
    return store.create_batch(config, source="business")


def _batch(store, batch_id):
    batch = _business_batch(store, batch_id)
    config = batch["config"]
    if (config.get("direct_discovery_kind") != VERSION or config.get("error_query_key") not in QUERIES
            or config["queries"] != [QUERIES[config["error_query_key"]]]
            or config.get("append_city", True) is not (config.get("error_query_key") not in _LITERAL_QUERY_KEYS)
            or (config.get("search_preset") != FIXED_FR_PRESET if config.get("error_query_key") == FIXED_FR_PRESET else "search_preset" in config)):
        raise ValueError("Le lot n'est pas une recherche d'erreurs publiques reconnue")
    return batch


def error_selection(item):
    """Conservative source selection, preserving every excluded discovery."""
    base = business_selection(item)
    if base != "business_candidate":
        return base
    try:
        normalize_url(item["url"])
    except (ValueError, UnicodeError):
        return "invalid_or_action_url"
    parsed = urlsplit(item["url"])
    path = unquote(parsed.path).rstrip("/")
    if _TECHNICAL_PATH.search(path):
        return "technical_wordpress_url"
    if _LOG_PATH.search(path):
        return "log_file_url"
    if _NON_HTML_FILE.search(path):
        return "non_html_file_url"
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if any(host == domain or host.endswith("." + domain) for domain in _PUBLISHERS):
        return "support_or_reference_publisher"
    if _EDITORIAL_PATH.search(parsed.path) or _EDITORIAL_TITLE.search(str(item.get("title") or "")):
        return "editorial_or_support_context"
    return "public_error_candidate"


def _seed_candidates(store, batch_id):
    config = _batch(store, batch_id)["config"]
    with store.transaction():
        for discovery in store.rows("SELECT * FROM discoveries WHERE batch_id=? ORDER BY id", (batch_id,)):
            item = json.loads(discovery["data_json"])
            if error_selection(item) != "public_error_candidate":
                continue
            url = normalize_url(item["url"])
            identity = site_key(url)
            existing = store.one("SELECT t.id FROM tasks t JOIN organizations o ON o.id=t.agency_id JOIN sites s ON s.id=o.site_id WHERE t.batch_id=? AND s.identity_key=? ORDER BY t.id LIMIT 1", (batch_id, identity))
            count = store.one("SELECT COUNT(DISTINCT agency_id) n FROM tasks WHERE batch_id=?", (batch_id,))["n"]
            if not existing and count >= config["max_businesses"]:
                continue
            site_id = store.site(url)
            organization = store.one("SELECT * FROM organizations WHERE site_id=?", (site_id,))
            if organization is None:
                cursor = store.db.execute("INSERT INTO organizations(site_id,name,role) VALUES (?,?,?)",
                                          (site_id, str(item.get("title") or parsed_host(url))[:300], "business"))
                organization = store.one("SELECT * FROM organizations WHERE id=?", (cursor.lastrowid,))
            store.db.execute("INSERT OR IGNORE INTO organization_roles(organization_id,role) VALUES (?,'business')", (organization["id"],))
            if existing:
                task = store.one("SELECT * FROM tasks WHERE id=?", (existing["id"],))
                url, kind = task["url"], task["kind"]
            else:
                kind = "error_candidate"
            store.enqueue(batch_id, organization["id"], url, kind, priority=1,
                          discovery_id=discovery["id"], evidence={"kind": "public_error_search_result",
                          "query": discovery["query"], "source": discovery["source"], "url_exact": discovery["url"],
                          "provider_observed_at": discovery["observed_at"], "selector_version": SELECTOR_VERSION})


def _record_candidate(store, task, page):
    # First record the actual page without agency extraction or business promotion.
    observation_id = record_page(store, {**task, "kind": "client"}, page)
    technical = analyze_observation(page)
    selection = error_selection({"url": page.get("final_url") or task["url"], "title": technical.get("title")})
    with store.transaction():
        store.enqueue(task["batch_id"], task["agency_id"], task["url"], task["kind"], priority=task["priority"],
                      evidence={"kind": "received_error_page_selection", "observation_id": observation_id,
                                "selection": selection, "selector_version": SELECTOR_VERSION})
        if selection != "public_error_candidate":
            return
        site = store.one("SELECT site_id FROM organizations WHERE id=?", (task["agency_id"],))
        store.db.execute("INSERT OR IGNORE INTO business_targets(batch_id,site_id,organization_id) VALUES (?,?,?)",
                         (task["batch_id"], site["site_id"], task["agency_id"]))
        store.db.execute("UPDATE tasks SET kind='client' WHERE id=?", (task["id"],))
        _record_business_page(store, {**task, "kind": "client"}, page)


def error_search_report(store, batch_id):
    batch = _batch(store, batch_id)
    discoveries = []
    for row in store.rows("SELECT * FROM discoveries WHERE batch_id=? ORDER BY id", (batch_id,)):
        item = json.loads(row.pop("data_json"))
        discoveries.append({**row, "data": item, "selection": error_selection(item)})
    page_selections = [json.loads(row["evidence_json"]) for row in store.rows("SELECT e.evidence_json FROM task_edges e JOIN tasks t ON t.id=e.task_id WHERE t.batch_id=? AND json_extract(e.evidence_json,'$.kind')='received_error_page_selection' ORDER BY e.id", (batch_id,))]
    return {"version": VERSION, "selector_version": SELECTOR_VERSION, "batch_id": batch_id, "state": batch["state"],
            "query_key": batch["config"]["error_query_key"], "query": batch["config"]["queries"][0],
            "summary": {"source_results": len(discoveries), "source_selection": dict(Counter(d["selection"] for d in discoveries)),
                        "received_page_selection": dict(Counter(d["selection"] for d in page_selections)),
                        "targets": store.one("SELECT COUNT(*) n FROM business_targets WHERE batch_id=?", (batch_id,))["n"]},
            "discoveries": discoveries, "page_selections": page_selections,
            "business": business_report(store, batch_id), "api_global": store.api_totals(),
            "limitations": ["Résultat moteur et extrait ne prouvent ni panne actuelle, ni WordPress, ni piratage.",
                            "L'erreur de connexion BDD seule ne prouve pas WordPress ; une preuve CMS distincte reste nécessaire au compteur.",
                            "Identité, activité et implantation restent inconnues si la page ne permet pas de les établir.",
                            "Ciblage France : zone de recherche, pas preuve d'adresse ou de clientèle française."]}


def run_error_search(store, batch_id, *, client=None, collector=collect_page, progress=print, stop_after=None):
    """One fixed Standard query and bounded received-page verification, resumable."""
    from .collection_schedule import checkpoint_limit, scheduled_collection
    if stop_after is not None and (type(stop_after) is not int or stop_after < 1):
        raise ValueError("stop_after doit être un entier positif")
    stop_after = checkpoint_limit(stop_after)
    _batch(store, batch_id)
    store.recover(batch_id)
    batch = _batch(store, batch_id)
    config = batch["config"]
    started = time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    state, reason, processed = "complete", None, 0
    try:
        if time.monotonic() >= deadline:
            raise BudgetExceeded("Durée totale du lot de recherche d'erreurs atteinte")
        with store.transaction():
            store.db.execute("UPDATE batches SET state='running',active_started_at=? WHERE id=?", (time.time(), batch_id))
        if client is None:
            raise ProviderError("Identifiants API requis pour cette recherche")
        submitted = store.one("SELECT id FROM api_calls WHERE batch_id=? AND operation='search_submit' AND query=?", (batch_id, config["queries"][0]))
        if submitted is None:
            account = store.one("SELECT id FROM api_calls WHERE batch_id=? AND operation='account' AND query='account'", (batch_id,))
            needed = 3 + (0 if account else 1)
            if store.api_totals()["calls"] + needed > store.api_call_limit(batch_id):
                raise BudgetExceeded("Appels API insuffisants pour soumettre puis récupérer la recherche d'erreurs")
        discover_agencies(store, batch_id, client, deadline, progress)
        _seed_candidates(store, batch_id)
        # An observation may have committed just before process interruption.
        # Recover its page-selection/promotion checkpoint without fetching again.
        for row in store.rows("SELECT t.*,o.id observation_id,o.page_json,o.observed_at,o.raw_expires_at FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=? AND t.kind='error_candidate' AND NOT EXISTS(SELECT 1 FROM task_edges e WHERE e.task_id=t.id AND json_extract(e.evidence_json,'$.kind')='received_error_page_selection') ORDER BY t.id", (batch_id,)):
            _record_candidate(store, row, _page_for_analysis(row))

        def complete_page(task, page):
            if task["kind"] == "error_candidate":
                _record_candidate(store, task, page)
            else:
                _record_business_page(store, task, page)
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?",
                                 (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))

        from .parallel_collection import public_concurrency, run_pending_pages
        parallel = public_concurrency(store) if collector is collect_page else 1
        use_pool = collector is collect_page and (parallel > 1 or scheduled_collection())
        if use_pool:
            processed = run_pending_pages(store, batch, deadline=deadline, progress=progress,
                                          cached_page=lambda task: _recent_refusal(store, task["url"]) or _cached_page(store, task, config),
                                          completed=complete_page, concurrency=parallel, stop_after=stop_after)
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
        while not use_pool:
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if task is None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BudgetExceeded("Durée totale du lot de recherche d'erreurs atteinte")
            page = _recent_refusal(store, task["url"]) or _cached_page(store, task, config)
            count = store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch_id,))["n"]
            if page is None and count >= config["max_gets"]:
                raise BudgetExceeded("Budget GET du lot de recherche d'erreurs atteint")
            with store.transaction():
                if task["attempts"] >= 2:
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint',updated_at=? WHERE id=?", (now(), task["id"]))
                    continue
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress(f"[{batch_id}] vérification erreur publique {task['url']}")
            if page is None:
                page = collector(task["url"], seconds=min(config["task_seconds"], remaining),
                                 max_requests=min(18, config["max_gets"] - count),
                                 before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]))
            complete_page(task, page)
            processed += 1
            if stop_after is not None and processed >= stop_after:
                state = "paused" if store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' LIMIT 1", (batch_id,)) else "complete"
                break
    except AccountRateDeferred as error:
        state, reason = "paused", str(error)
        progress(reason)
    except (BudgetExceeded, ProviderError) as error:
        state, reason = ("limited" if isinstance(error, BudgetExceeded) else "provider_error"), str(error)
        progress(reason)
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    qualify_batch(store, batch_id)
    analyze_front_batch(store, batch_id)
    result = error_search_report(store, batch_id)
    result["limit_reason"] = reason
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Recherche publique d'erreurs WordPress, sans test actif")
    parser.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    parser.add_argument("--query", choices=sorted(QUERIES), default="critical_fr")
    parser.add_argument("--resume")
    parser.add_argument("--new", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--credentials", type=Path, default=Path(".env.local"))
    args = parser.parse_args(argv)
    from .cli import runner_lock
    try:
        with (nullcontext() if args.report else runner_lock(args.db)), Store(args.db, readonly=args.report) as store:
            if args.report:
                if not args.resume:
                    raise ValueError("--report exige --resume IDENTIFIANT")
                result = error_search_report(store, args.resume)
            else:
                batch = args.resume or create_error_search(store, args.query, new=args.new)
                print("Recherche d'erreurs : " + batch, flush=True)
                result = run_error_search(store, batch, client=DataForSEOClient(load_credentials(args.credentials)),
                                          progress=lambda message: print(message, flush=True))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if args.report or result["state"] == "complete" else 2
    except (ValueError, OSError, ProviderError) as error:
        print(str(error))
        return 2
    except KeyboardInterrupt:
        print("Interruption conservée ; reprendre le même lot avec --resume.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
