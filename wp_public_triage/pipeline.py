"""Parcours agence → référence → site, sans analyse de sécurité ni envoi commercial."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from .collection import collect_page, normalize_url, host_key
from .dataforseo import DataForSEOClient, ProviderError, SEARCH_COST_USD, standard_search_cost
from .discovery import discovery_selection
from .references import EXTRACTOR_VERSION, extract_page
from .storage import BudgetExceeded, Store, dumps, now, microusd


DEFAULTS = {
    "city": "Lyon", "country": "France", "language": "fr", "max_cost_usd": "0.10",
    "max_agencies": 10, "max_pages_per_agency": 8, "max_projects_per_agency": 5,
    "max_clients_per_agency": 5,
    "max_depth": 2, "max_gets": 300, "task_seconds": 60, "max_seconds": 600,
    "queries": ["agence WordPress Lyon", "agence développement WordPress Lyon", "agence création site WordPress Lyon"],
    "extractor_version": EXTRACTOR_VERSION, "engine_location": "France", "raw_retention_days": 30,
    "cache_max_age_hours": 24, "geography_policy": "search_relevance",
}

# L'extension autorise davantage de pages, sans augmenter les bornes réseau ou API.
EXTENSION_LIMITS = {
    "max_pages_per_agency": 20, "max_projects_per_agency": 12,
    "max_clients_per_agency": 12, "max_depth": 3,
    "max_gets": 300, "max_seconds": 600, "task_seconds": 60,
}

STATIC_SOURCE_REASON = "Ressource statique publiée ; preuve conservée, exploration HTML non effectuée"
_SOURCE_LINK_KINDS = {"portfolio", "project", "qualification"}
_STATIC_SOURCE_PATH = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|pdf|zip|mp4|css|js)$", re.I)


def _static_source_resource(url):
    # This is a queue policy, not a content-type or HTTP-success assertion.
    # Leave extensionless URLs and paths such as /project.jpg/ observable.
    return bool(_STATIC_SOURCE_PATH.search(urlsplit(url).path))


def _skip_static_source(store, task):
    """Keep an automatic internal resource's provenance without visiting it.

    Explicit roots/edges, client destinations and already observed tasks remain
    under their original policy. In particular this does not filter assets from
    a requested front/browser inspection or turn an old failure into a success.
    """
    if (task["state"] != "pending" or task["kind"] not in _SOURCE_LINK_KINDS
            or not _static_source_resource(task["url"])):
        return False
    if store.one("SELECT id FROM observations WHERE task_id=? LIMIT 1", (task["id"],)):
        return False
    edges = store.rows("""SELECT p.url,p.kind,p.batch_id,p.agency_id FROM task_edges e
        LEFT JOIN tasks p ON p.id=e.parent_task_id WHERE e.task_id=?""", (task["id"],))
    if not edges or any(edge["url"] is None or edge["batch_id"] != task["batch_id"]
                        or edge["agency_id"] != task["agency_id"]
                        or edge["kind"] not in {"agency", *_SOURCE_LINK_KINDS}
                        or host_key(edge["url"]) != host_key(task["url"]) for edge in edges):
        return False
    changed = store.db.execute("""UPDATE tasks SET state='skipped',error=?,updated_at=?
        WHERE id=? AND state='pending'
        AND NOT EXISTS(SELECT 1 FROM observations WHERE task_id=tasks.id)""",
        (STATIC_SOURCE_REASON, now(), task["id"]))
    return changed.rowcount == 1


@dataclass(frozen=True)
class RequestReservation:
    db_path: str
    batch_id: str
    task_id: int

    def __call__(self, url):
        # Le collecteur s'exécute dans un autre processus : aucune connexion héritée.
        with Store(self.db_path, maintenance=False) as store:
            store.reserve_get(self.batch_id, self.task_id, url)


def configuration(city="Lyon", max_cost_usd="0.10", search_mode="live"):
    if not city.strip() or len(city) > 100 or any(ord(c) < 32 for c in city) or ":" in city:
        raise ValueError("Ville de recherche invalide")
    cap = microusd(max_cost_usd)
    if not 0 < cap <= 100_000:
        raise ValueError("Plafond supérieur à 0 et inférieur ou égal à 0,10 USD requis")
    if search_mode not in {"live", "standard"}:
        raise ValueError("Mode de recherche inconnu")
    queries = [query.replace("Lyon", city) for query in DEFAULTS["queries"]]
    return {**DEFAULTS, "city": city, "max_cost_usd": str(Decimal(cap) / 1_000_000),
            "search_mode": search_mode, "poll_seconds": 60,
            "queries": queries[:1] if search_mode == "standard" else queries}


def extend_batch(store, parent_batch_id, **limits):
    """Créer une exploration bornée depuis les résultats conservés d'un lot.

    Aucun appel fournisseur n'est requis. Les quotas HTTP et de durée appartiennent
    à ce nouveau lot explicite ; le registre financier reste commun à toute la base.
    """
    unknown = set(limits) - set(EXTENSION_LIMITS)
    if unknown:
        raise ValueError("Limites d'extension inconnues : " + ", ".join(sorted(unknown)))
    selected = {**EXTENSION_LIMITS, **limits}
    for key, value in selected.items():
        if type(value) is not int or not 1 <= value <= EXTENSION_LIMITS[key]:
            raise ValueError("%s doit être un entier entre 1 et %s" % (key, EXTENSION_LIMITS[key]))
    parent = store.batch(parent_batch_id)
    if parent["source"] == "business" or parent["config"].get("channel") == "business":
        raise ValueError("L'extension de portfolios concerne les agences ; reprendre le lot business ou créer une nouvelle recherche explicite")
    if not store.one("SELECT id FROM discoveries WHERE batch_id=? LIMIT 1", (parent_batch_id,)):
        raise ValueError("Le lot parent ne contient aucun résultat de découverte à étendre")
    config = {**DEFAULTS, **parent["config"], **selected,
              "extractor_version": EXTRACTOR_VERSION, "parent_batch_id": parent_batch_id,
              "geography_policy": "search_relevance", "cache_max_age_hours": 48,
              "extension_reason": "user_requested_deeper_portfolios"}
    # Un éventuel mapping hérité décrivait le parent ; le nouveau mapping est propre au lot.
    config.pop("parent_discovery_ids", None)
    with store.transaction():
        batch_id = store.create_batch(config, source="extension")
        config["parent_discovery_ids"] = store.copy_discoveries(parent_batch_id, batch_id)
        store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch_id))
    return batch_id


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BudgetExceeded("Durée totale du lot atteinte")
    return remaining


def _search_options(config):
    # Keep historical client calls unchanged, including legacy test adapters.
    if "append_city" in config and type(config["append_city"]) is not bool:
        raise ValueError("Le choix d'ajout de ville doit être booléen")
    options = {"append_city": config["append_city"]} if "append_city" in config else {}
    if "search_preset" in config:
        if config.get("search_mode") != "standard" or config["search_preset"] is None:
            raise ValueError("Le preset de recherche exige le mode Standard explicite")
        options["preset"] = config["search_preset"]
    return options


class AccountRateDeferred(BudgetExceeded):
    """A known local endpoint cadence requires a later invocation, no sleep."""
    def __init__(self, retry_after_seconds):
        self.retry_after_seconds = max(0, retry_after_seconds)
        super().__init__("Cadence du contrôle de compte atteinte ; reprendre après %.1f seconde(s), sans nouvel appel." % self.retry_after_seconds)


def _account_clock():
    return datetime.now(timezone.utc)


def _account_date(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Date de contrôle de compte sans fuseau")
    return parsed


def authorize_account_rate_retry(store, call_id, reason):
    """Authorize one free account GET after a proved zero-cost 40202 refusal.

    This writes only a dated amendment. It never requests the API, changes the
    original ledger row or authorizes a POST/retry of an uncertain operation.
    """
    if type(call_id) is not int or call_id < 1 or not isinstance(reason, str) or not reason.strip() or len(reason) > 4000:
        raise ValueError("Appel précis et motif explicite requis")
    key = "account_rate_retry:" + str(call_id)
    with store.transaction():
        call = store.one("SELECT * FROM api_calls WHERE id=?", (call_id,))
        if (not call or call["operation"] != "account" or call["query"] != "account"
                or call["state"] != "failed" or call["actual_microusd"] != 0
                or not re.fullmatch(r"(?:Tâche DataForSEO non aboutie|Appel DataForSEO refusé ou structure de tâche invalide) \(code API 40202\)\.", call.get("error") or "")):
            raise ValueError("Seul un contrôle de compte refusé 40202 à coût confirmé nul peut être amendé")
        cooldown = _account_date(call["created_at"]) + timedelta(seconds=60)
        if _account_clock() < cooldown:
            raise ValueError("Le délai de 60 secondes du refus doit être écoulé avant autorisation")
        existing = store.one("SELECT value FROM metadata WHERE key=?", (key,))
        if existing:
            return json.loads(existing["value"])
        amendment = {"version": "account-rate-retry-1", "original_call_id": call_id,
                     "batch_id": call["batch_id"], "operation": "account",
                     "retry_query": "account-rate-retry-" + str(call_id), "max_attempts": 1,
                     "authorized_at": _account_clock().isoformat(), "not_before": cooldown.isoformat(),
                     "reason": reason.strip()}
        store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?)", (key, dumps(amendment)))
    return amendment


def _account_call(store, batch_id):
    """Resolve only the canonical account operation and its explicit amendment."""
    original = store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='account' AND query='account'", (batch_id,))
    query = "account"
    if original and original["state"] != "done":
        row = store.one("SELECT value FROM metadata WHERE key=?", ("account_rate_retry:" + str(original["id"]),))
        if row:
            amendment = json.loads(row["value"])
            expected = "account-rate-retry-" + str(original["id"])
            if (amendment.get("version") != "account-rate-retry-1" or amendment.get("original_call_id") != original["id"]
                    or amendment.get("batch_id") != batch_id or amendment.get("operation") != "account"
                    or amendment.get("retry_query") != expected or amendment.get("max_attempts") != 1
                    or original["state"] != "failed" or original["actual_microusd"] != 0
                    or _account_date(amendment["not_before"]) != _account_date(original["created_at"]) + timedelta(seconds=60)
                    or not re.search(r"\(code API 40202\)\.$", original.get("error") or "")):
                raise ValueError("Amendement du contrôle de compte invalide")
            remaining = (_account_date(amendment["not_before"]) - _account_clock()).total_seconds()
            if remaining > 0:
                raise AccountRateDeferred(remaining)
            query = expected
    return query, store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='account' AND query=?", (batch_id, query))


def _account_retry_available(store, batch_id):
    query, call = _account_call(store, batch_id)
    return query != "account" and (call is None or call["state"] == "done")


def _guard_account_rate(store):
    # Official User Data cadence is 6/minute; a retained lower account-specific
    # limit wins. Count every attempted account GET, including known failures.
    limit = 6
    for row in store.rows("SELECT result_json FROM api_calls WHERE operation='account' AND state='done' ORDER BY id DESC"):
        raw = json.loads(row["result_json"]).get("rate_limits", {}).get("minute", {}).get("appendix", {}).get("user_data")
        try:
            value = int(raw) if not isinstance(raw, bool) else 0
        except (TypeError, ValueError):
            continue
        if value > 0:
            limit = min(limit, value)
            break
    clock = _account_clock()
    recent = [_account_date(row["created_at"]) for row in store.rows("SELECT created_at FROM api_calls WHERE operation='account'")
              if _account_date(row["created_at"]) >= clock - timedelta(seconds=60)]
    if len(recent) >= limit:
        expiry = sorted(recent)[len(recent) - limit] + timedelta(seconds=60.001)
        raise AccountRateDeferred((expiry - clock).total_seconds())


def _api_operation(store, batch_id, client, operation, query, deadline):
    remaining = _remaining(deadline)
    batch = store.batch(batch_id)
    estimates = {"search": SEARCH_COST_USD, "search_submit": standard_search_cost(batch["config"].get("search_preset"))}
    estimate = estimates.get(operation, Decimal("0"))
    with store.transaction():
        if operation == "account":
            if query != "account":
                raise ValueError("Le contrôle de compte doit utiliser sa clé canonique")
            query, existing = _account_call(store, batch_id)
            if existing is None:
                _guard_account_rate(store)
        call, fresh = store.reserve_api(batch_id, operation, query, estimate)
    if not fresh:
        if call["state"] == "done":
            return call["id"], json.loads(call["result_json"])
        raise ProviderError("Appel précédent non abouti ; aucun nouvel appel automatique.",
                            indeterminate=call["state"] in {"running", "indeterminate"})
    client.timeout = min(30, remaining)
    try:
        # A campaign's display label may list several cities. Keep the actual
        # provider keyword aligned with its individual, preserved query.
        search_city = batch["config"].get("search_city_by_query", {}).get(query, batch["city"])
        if operation == "account":
            result = client.account()
        elif operation == "search":
            result = client.search(query, city=search_city, **_search_options(batch["config"]))
        elif operation == "search_submit":
            result = client.submit_search(query, city=search_city, **_search_options(batch["config"]))
        elif operation == "search_result":
            options = {"preset": batch["config"]["search_preset"]} if "search_preset" in batch["config"] else {}
            result = client.get_search(query.split("#", 1)[0], **options)
        elif operation == "tasks_ready":
            result = client.pending_tasks_ready()
        else:
            raise ValueError("Opération API inconnue")
    except ProviderError as error:
        store.finish_api(call["id"], error=str(error), indeterminate=error.indeterminate,
                         reported_cost=error.reported_cost)
        raise
    store.finish_api(call["id"], result=result)
    return call["id"], result


def _validate_search_config(batch):
    # Check the real connector's local tariff/keyword guard before even the
    # account GET or a ledger reservation. Configuration errors are not an API
    # outage, and must not strand a conservative paid-call reservation.
    if batch["config"].get("search_provider") == "firecrawl":
        raise ValueError("Ce lot utilise Firecrawl Search dans la file de gestion")
    if batch["config"].get("database_discovery_kind") or batch["config"].get("database_source"):
        raise ValueError("Cette source utilise son API dédiée, sans soumission SERP")
    if batch["config"].get("discovery_profile_kind") or batch["config"].get("search_profile"):
        from .discovery_profiles import validate_discovery_profile_configuration
        validate_discovery_profile_configuration(batch["config"])
    try:
        for query in batch["config"]["queries"]:
            city = batch["config"].get("search_city_by_query", {}).get(query, batch["city"])
            DataForSEOClient._search_payload(query, city, "France", "fr", **_search_options(batch["config"]))
    except ProviderError as error:
        raise ValueError("Validation locale de la recherche : " + str(error)) from None


def _standard_read_liability(store):
    """Leave one result GET per pending task and one readiness GET per batch.

    These are conservative local call slots, not new ledger reservations or a
    guarantee of readiness. The ordinary reader keeps its original retry guard.
    """
    pending = set()
    for call in store.rows("SELECT batch_id,result_json FROM api_calls WHERE operation='search_submit' AND state='done'"):
        task_id = json.loads(call["result_json"])["task_id"]
        completed = any(row["state"] == "done" and json.loads(row["result_json"]).get("state") == "done"
                        for row in _standard_reads(store, call["batch_id"], task_id))
        if not completed:
            pending.add((call["batch_id"], task_id))
    return pending


def _partial_standard_batches(store):
    partial = {}
    for row in store.rows("SELECT id FROM batches WHERE source IN ('dataforseo','business') AND state!='complete'"):
        batch = store.batch(row["id"])
        config = batch["config"]
        if config.get("search_mode") != "standard":
            continue
        queries = config["queries"]
        paid = {call["query"] for call in store.rows("SELECT query FROM api_calls WHERE batch_id=? AND operation='search_submit' AND state='done'", (batch["id"],))}
        missing = [query for query in queries if query not in paid]
        if missing and paid.intersection(queries):
            partial[batch["id"]] = {"batch": batch, "missing": missing}
    return partial


def _guard_standard_submission(store, batch, fresh):
    """Cover the reader's whole-batch POST-before-GET protocol, never a prefix."""
    if not fresh:
        return
    partial = _partial_standard_batches(store)
    if partial and batch["id"] not in partial:
        raise BudgetExceeded("Reprendre les lots Standard partiellement engagés avant tout nouveau lot payant")
    obligations = {key: value for key, value in partial.items() if key != batch["id"]}
    obligations[batch["id"]] = {"batch": batch, "missing": fresh}
    pending = _standard_read_liability(store)
    pending_batches = {parent for parent, _ in pending}
    needed = len(pending) + len(pending_batches)
    money = 0
    for parent, value in obligations.items():
        missing = len(value["missing"])
        money += missing * microusd(standard_search_cost(value["batch"]["config"].get("search_preset")))
        _, account = _account_call(store, parent)
        needed += 2 * missing + (parent not in pending_batches) + (not account or account["state"] != "done")
    totals = store.api_totals()
    if totals["calls"] + needed > store.api_call_limit(batch["id"]):
        raise BudgetExceeded("Appels API insuffisants pour tous les POST restants et leurs récupérations Standard")
    try:
        store.check_api_cost(batch["id"], money)
    except BudgetExceeded:
        raise BudgetExceeded("Plafond API insuffisant pour tous les POST restants du lot Standard") from None


def submit_standard_queries(store, batch_id, client, *, max_submissions=3, seconds=30):
    """Submit one whole batch once; never poll, retrieve, collect or wait.

    The normal discovery run consumes the same ledger entries and task IDs.
    Submission time belongs to the existing batch; its quotas are never reset.
    Callers must hold the same runner lock used for ordinary collection.
    """
    if type(max_submissions) is not int or not 1 <= max_submissions <= 3:
        raise ValueError("De une à trois soumissions Standard requises")
    if type(seconds) not in {int, float} or not 0 < seconds <= 30:
        raise ValueError("Durée de pré-envoi supérieure à zéro et inférieure ou égale à 30 secondes requise")
    batch = store.batch(batch_id)
    config = batch["config"]
    if batch["source"] not in {"dataforseo", "business"} or config.get("search_mode") != "standard":
        raise ValueError("Le pré-envoi exige un lot de recherche Standard")
    _validate_search_config(batch)
    if batch["state"] in {"complete", "limited"} or (batch["state"] == "provider_error" and not _account_retry_available(store, batch_id)):
        return {"batch_id": batch_id, "submitted": 0, "reused": 0, "state": batch["state"], "task_ids": []}
    existing, fresh = [], []
    for query in config["queries"]:
        call = store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation='search_submit' AND query=?", (batch_id, query))
        if call is not None:
            if call["state"] != "done":
                raise ProviderError("Soumission précédente non aboutie ; aucun nouveau pré-envoi automatique.",
                                    indeterminate=call["state"] in {"running", "indeterminate"})
            existing.append(json.loads(call["result_json"])["task_id"])
        else:
            fresh.append(query)
    remaining_submissions = len(fresh)
    result = {"batch_id": batch_id, "submitted": 0, "reused": len(existing),
              "state": "submitted", "task_ids": existing, "pending_submissions": remaining_submissions}
    if not fresh:
        return result
    if len(fresh) > max_submissions:
        return {**result, "state": "paused", "stop_reason": "Le lot entier dépasse la borne de pré-envoi ; aucun POST effectué."}
    if client is None:
        raise ProviderError("Identifiants API requis pour le pré-envoi Standard")
    if batch["active_started_at"] is not None:
        raise ValueError("Un lot actif doit terminer ou reprendre son exécution avant le pré-envoi")
    remaining = config["max_seconds"] - batch["elapsed_seconds"]
    if remaining <= 0:
        raise BudgetExceeded("Durée persistante du lot atteinte avant le pré-envoi")
    estimate = standard_search_cost(config.get("search_preset"))
    _, account_call = _account_call(store, batch_id)
    if account_call and account_call["state"] != "done":
        raise ProviderError("Contrôle de compte précédent non abouti ; aucun nouveau pré-envoi automatique.",
                            indeterminate=account_call["state"] in {"running", "indeterminate"})

    _guard_standard_submission(store, batch, fresh)
    started = time.monotonic()
    deadline = started + min(seconds, remaining)
    with store.transaction():
        store.db.execute("UPDATE batches SET active_started_at=? WHERE id=?", (time.time(), batch_id))
    try:
        _, account = _api_operation(store, batch_id, client, "account", "account", deadline)
        if Decimal(account["balance_usd"]) < estimate * len(fresh):
            raise ProviderError("Crédit API disponible insuffisant pour une recherche.")
        for index, query in enumerate(fresh):
            _guard_standard_submission(store, batch, fresh[index:])
            _, submitted = _api_operation(store, batch_id, client, "search_submit", query, deadline)
            result["submitted"] += 1
            result["pending_submissions"] -= 1
            result["task_ids"].append(submitted["task_id"])
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=NULL WHERE id=?",
                             (batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    if result["pending_submissions"]:
        result["state"] = "paused"
    return result


def discover_agencies(store, batch_id, client, deadline, progress=print):
    batch = store.batch(batch_id)
    _validate_search_config(batch)
    if batch["config"].get("search_mode") == "standard":
        fresh = [query for query in batch["config"]["queries"] if not store.one(
            "SELECT id FROM api_calls WHERE batch_id=? AND operation='search_submit' AND query=?", (batch_id, query))]
        _guard_standard_submission(store, batch, fresh)
    _, account = _api_operation(store, batch_id, client, "account", "account", deadline)
    estimate = standard_search_cost(batch["config"].get("search_preset")) if batch["config"].get("search_mode") == "standard" else SEARCH_COST_USD
    if Decimal(account["balance_usd"]) < estimate:
        raise ProviderError("Crédit API disponible insuffisant pour une recherche.")
    if batch["config"].get("search_mode") == "standard":
        return _discover_standard(store, batch_id, client, deadline, progress)
    for query in batch["config"]["queries"]:
        _remaining(deadline)
        call_id, result = _api_operation(store, batch_id, client, "search", query, deadline)
        with store.transaction():
            for item in result["items"]:
                # Conserver le résultat exact avant toute normalisation de navigation.
                store.add_discovery(batch_id, "dataforseo", query, item, call_id)


def _discover_standard(store, batch_id, client, deadline, progress=print):
    """Soumission unique ; attentes et récupérations gratuites journalisées séparément."""
    pending = {}
    for query in store.batch(batch_id)["config"]["queries"]:
        _, submitted = _api_operation(store, batch_id, client, "search_submit", query, deadline)
        task_id = submitted["task_id"]
        reads = _standard_reads(store, batch_id, task_id)
        completed = next((call for call in reads if call["state"] == "done" and json.loads(call["result_json"]).get("state") == "done"), None)
        if completed is not None:
            _store_search_items(store, batch_id, query, completed["id"], json.loads(completed["result_json"]))
        else:
            pending[task_id] = query
    while pending:
        _remaining(deadline)
        if store.api_totals()["calls"] >= store.api_call_limit(batch_id) - len(pending):
            raise BudgetExceeded("Limite API proche ; tâches Standard conservées sans nouvelle soumission")
        poll = store.db.execute("SELECT COUNT(*) FROM api_calls WHERE batch_id=? AND operation='tasks_ready'", (batch_id,)).fetchone()[0] + 1
        _, ready = _api_operation(store, batch_id, client, "tasks_ready", "poll-%s" % poll, deadline)
        for task_id in list(pending):
            if task_id not in ready["task_ids"]:
                continue
            reads = _standard_reads(store, batch_id, task_id)
            key = task_id if not reads else "%s#%s" % (task_id, len(reads) + 1)
            call_id, result = _api_operation(store, batch_id, client, "search_result", key, deadline)
            if result.get("state") != "done":
                continue
            _store_search_items(store, batch_id, pending.pop(task_id), call_id, result)
        if pending:
            progress("Source Standard : %s tâche(s) en attente ; prochaine vérification bornée." % len(pending))
            time.sleep(min(store.batch(batch_id)["config"]["poll_seconds"], _remaining(deadline)))


def _standard_reads(store, batch_id, task_id):
    return store.rows("SELECT * FROM api_calls WHERE batch_id=? AND operation='search_result' AND (query=? OR query LIKE ?) ORDER BY id DESC",
                      (batch_id, task_id, task_id + "#%"))


def _store_search_items(store, batch_id, query, call_id, result, *, observed_at=None):
    with store.transaction():
        for item in result["items"]:
            store.add_discovery(batch_id, "dataforseo", query, item, call_id, observed_at=observed_at)


def import_sources(store, batch_id, path):
    """Import d'URL explicites, conservé comme import et jamais comme recherche Web."""
    source = Path(path)
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    imported = 0
    with store.transaction():
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            normalize_url(line)
            store.add_discovery(batch_id, "import", str(source.resolve()),
                                {"url": line, "title": "", "line": number, "rank": imported + 1})
            imported += 1
            if imported >= 100:
                break
    return imported


def seed_agencies(store, batch_id):
    config = store.batch(batch_id)["config"]
    selected = set()
    with store.transaction():
        for discovery in store.rows("SELECT * FROM discoveries WHERE batch_id=? ORDER BY id", (batch_id,)):
            item = json.loads(discovery["data_json"])
            if discovery_selection(item) != "agency_candidate":
                continue
            try:
                url = normalize_url(item["url"])
            except (ValueError, UnicodeError):
                continue
            # Dédoublonnage des agences par site, sans fusion implicite des alias.
            site = store.site(url)
            existing = store.one("SELECT id FROM organizations WHERE site_id=?", (site,))
            if site not in selected and len(selected) >= config["max_agencies"]:
                continue
            agency_id = existing["id"] if existing else store.agency(url, item.get("title"))
            selected.add(site)
            entry = store.one("SELECT url FROM tasks WHERE batch_id=? AND agency_id=? AND kind='agency' ORDER BY id LIMIT 1", (batch_id, agency_id))
            store.enqueue(batch_id, agency_id, entry["url"] if entry else url, "agency", discovery_id=discovery["id"],
                          evidence={"url_exact": discovery["url"], "query": discovery["query"], "source": discovery["source"],
                                    **({"parent_discovery_id": config["parent_discovery_ids"][str(discovery["id"])],
                                        "parent_batch_id": config["parent_batch_id"]}
                                       if str(discovery["id"]) in config.get("parent_discovery_ids", {}) else {})}, priority=0)


def _queue_links(store, task, extraction, observation_id):
    config = store.batch(task["batch_id"])["config"]
    if task["kind"] == "client" or task["depth"] >= config["max_depth"]:
        return
    links = sorted(extraction.get("internal_links", []), key=lambda link: {"portfolio": 0, "project": 1, "qualification": 2}.get(link["role"], 3))
    for link in links:
        role = link["role"]
        try:
            url = normalize_url(link.get("fetch_url") or link["url"])
        except (ValueError, UnicodeError):
            continue
        if host_key(url) != host_key(task["url"]) or url == task["url"]:
            continue
        existing = store.one("SELECT id,kind FROM tasks WHERE batch_id=? AND agency_id=? AND url=? AND kind!='client'", (task["batch_id"], task["agency_id"], url))
        if existing:
            role = existing["kind"]
        if role in _SOURCE_LINK_KINDS and _static_source_resource(url):
            resource_id = store.enqueue(task["batch_id"], task["agency_id"], url, role,
                                        task["depth"] + 1, 4, parent_task_id=task["id"],
                                        evidence={**link, "observation_id": observation_id})
            resource = store.one("SELECT * FROM tasks WHERE id=?", (resource_id,))
            _skip_static_source(store, resource)
            extraction.setdefault("deferred_links", []).append({**link, "reason": "static_resource"})
            continue
        count = store.db.execute("SELECT COUNT(*) FROM tasks WHERE batch_id=? AND agency_id=? AND kind!='client' AND state!='skipped'", (task["batch_id"], task["agency_id"])).fetchone()[0]
        role_count = store.db.execute("SELECT COUNT(*) FROM tasks WHERE batch_id=? AND agency_id=? AND kind=? AND state!='skipped'", (task["batch_id"], task["agency_id"], role)).fetchone()[0]
        role_limit = config["max_projects_per_agency"] if role == "project" else 2
        if not existing and (count >= config["max_pages_per_agency"] or role_count >= role_limit):
            extraction.setdefault("deferred_links", []).append({**link, "reason": "page_budget"})
            continue
        store.enqueue(task["batch_id"], task["agency_id"], url, role, task["depth"] + 1,
                      {"portfolio": 1, "project": 2, "qualification": 3}.get(role, 4),
                      parent_task_id=task["id"], evidence={**link, "observation_id": observation_id})


def record_page(store, task, page):
    """Résultat, preuves et progression validés ensemble ; rejouer n'ajoute rien."""
    role = "client" if task["kind"] == "site_page" else task["kind"] if task["kind"] in {"agency", "portfolio", "project", "client"} else "agency"
    extraction = {}
    content_type = page.get("content_type", "").lower()
    usable = (page.get("status") == 200 and not page.get("error") and not page.get("external_redirect")
              and not page.get("compressed") and (not content_type or "html" in content_type or "text/plain" in content_type))
    if usable:
        batch = store.batch(task["batch_id"])
        extraction = extract_page(page["final_url"], page.get("text", ""), city=batch["city"], role=role,
                                  cities=batch["config"].get("cities"))
    partial = bool(page.get("truncated") or extraction.get("coverage", {}).get("limits_reached"))
    config = store.batch(task["batch_id"])["config"]
    state = "done" if usable and not partial else ("partial" if usable else "blocked")
    if extraction.get("coverage", {}).get("challenge"):
        state = "blocked"
        usable = False
        page["error"] = "Challenge anti-robot ; contenu non observé"
    with store.transaction():
        existing = store.one("SELECT id FROM observations WHERE task_id=?", (task["id"],))
        if existing:
            return existing["id"]
        expires = (datetime.now(timezone.utc) + timedelta(days=config.get("raw_retention_days", 30))).isoformat(timespec="seconds")
        if page.get("reused_observation_id"):
            origin = store.one("SELECT raw_expires_at FROM observations WHERE id=?", (page["reused_observation_id"],))
            if origin:
                expires = origin["raw_expires_at"]
        stored_extraction = {key: value for key, value in extraction.items() if key != "text"}
        cursor = store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                  (task["id"], page.get("fetched_at", now()), dumps(page), dumps(stored_extraction), expires))
        obs_id = cursor.lastrowid
        store.db.execute("INSERT OR IGNORE INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json) VALUES (?,?,?,?)",
                         (obs_id, extraction.get("extractor_version", "none"), now(), dumps(stored_extraction)))
        for redirect in page.get("redirects", []):
            store.db.execute("INSERT OR IGNORE INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)",
                             (store.site(task["url"]), obs_id, redirect["url"], redirect["destination"], redirect["status"]))
        if usable and task["kind"] not in {"client", "site_page"}:
            for ref in extraction.get("references", []):
                ref = {**ref, "source_url": page["final_url"], "source_observed_at": page.get("fetched_at"), "partial_source": partial,
                       "extractor_version": extraction.get("extractor_version", "unknown")}
                store.claim(task["agency_id"], obs_id, ref)
                if ref.get("url") and not partial and ref.get("state") == "candidate":
                    try:
                        target = normalize_url(ref.get("fetch_url") or ref["url"])
                    except (ValueError, UnicodeError):
                        continue
                    client_count = store.db.execute("SELECT COUNT(*) FROM tasks WHERE batch_id=? AND agency_id=? AND kind='client' AND state!='skipped'", (task["batch_id"], task["agency_id"])).fetchone()[0]
                    existing_client = store.one("SELECT id FROM tasks WHERE batch_id=? AND agency_id=? AND kind='client' AND url=?", (task["batch_id"], task["agency_id"], target))
                    if not existing_client and client_count >= config.get("max_clients_per_agency", config["max_projects_per_agency"]):
                        continue
                    store.enqueue(task["batch_id"], task["agency_id"], target, "client", priority=1,
                                  parent_task_id=task["id"], evidence={**ref, "observation_id": obs_id})
            if not partial:
                _queue_links(store, task, extraction, obs_id)
            stored_extraction = {key: value for key, value in extraction.items() if key != "text"}
            store.db.execute("UPDATE observations SET extraction_json=? WHERE id=?", (dumps(stored_extraction), obs_id))
        for origin, delay in page.get("crawl_delays", {}).items():
            host = urlsplit(origin).hostname
            store.db.execute("INSERT INTO host_limits(host,last_start,delay_seconds) VALUES (?,0,?) ON CONFLICT(host) DO UPDATE SET delay_seconds=MAX(delay_seconds,excluded.delay_seconds)", (host, max(1.05, delay)))
        for request in store.rows("SELECT DISTINCT url FROM http_calls WHERE task_id=?", (task["id"],)):
            store.db.execute("UPDATE host_limits SET last_start=MAX(last_start,?) WHERE host=?", (time.time(), urlsplit(request["url"]).hostname))
        store.db.execute("UPDATE tasks SET state=?,error=?,updated_at=? WHERE id=?", (state, page.get("error"), now(), task["id"]))
    return obs_id


def _cached_page(store, task, config):
    """Cache de collecte, non d'extraction : le rôle courant sera réévalué.

    Les refus, challenges et erreurs restent observés tels quels pendant la durée
    de cache configurée (24 h par défaut, 48 h pour l'extension du lot précédent) ;
    créer un lot d'extension ne les transforme pas en tentative de contournement.
    La date et l'expiration de la collecte d'origine ne sont jamais rafraîchies.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.get("cache_max_age_hours", 24))
    rows = store.rows("SELECT o.id,o.observed_at,o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.url=? ORDER BY o.id DESC", (task["url"],))
    for row in rows:
        page = json.loads(row["page_json"])
        try:
            fetched = datetime.fromisoformat(page.get("fetched_at") or row["observed_at"])
            if fetched.tzinfo is None:
                continue
        except (ValueError, TypeError):
            continue
        if fetched < cutoff or fetched > datetime.now(timezone.utc):
            continue
        if page.get("profile") != "direct" or page.get("raw_expired"):
            continue
        # Les pages utilisables doivent encore avoir leur HTML ; un refus n'en exige pas.
        if page.get("status") == 200 and not page.get("error") and "text" not in page:
            continue
        page.setdefault("fetched_at", row["observed_at"])
        page["reused_observation_id"] = row["id"]
        return page
    return None


def run_batch(store, batch_id, client=None, collector=collect_page, progress=print, stop_after=None):
    """Reprendre un lot sans répéter ses appels API ou ses tâches terminées.

    stop_after sert aux recettes d'interruption et aux petites revues progressives.
    Un lot d'extension réutilise les découvertes existantes sans recherche API.
    Tous les lots partagent le registre financier ; les appels API en erreur ne
    sont jamais retentés automatiquement.
    """
    from .collection_schedule import checkpoint_limit, scheduled_collection
    if store.batch(batch_id)["source"] == "business":
        raise ValueError("Un lot d'entreprises utilise le parcours run_business")
    store.recover(batch_id)
    stop_after = checkpoint_limit(stop_after)
    batch = store.batch(batch_id)
    config = batch["config"]
    started = time.monotonic()
    deadline = started + max(0, config["max_seconds"] - batch["elapsed_seconds"])
    processed = 0
    state = "complete"
    try:
        _remaining(deadline)
        with store.transaction():
            store.db.execute("UPDATE batches SET active_started_at=?,state='running' WHERE id=?", (time.time(), batch_id))
        if batch["source"] == "dataforseo":
            if client is None:
                raise ProviderError("Identifiants API requis pour ce lot.")
            discover_agencies(store, batch_id, client, deadline, progress)
        elif batch["source"] == "firecrawl":
            from .firecrawl import load_discoveries
            load_discoveries(store, batch)
        seed_agencies(store, batch_id)
        from .parallel_collection import public_concurrency, run_pending_pages
        parallel = public_concurrency(store) if collector is collect_page else 1
        use_pool = collector is collect_page and (parallel > 1 or scheduled_collection())
        if use_pool:
            def skip_static(task):
                if task["kind"] not in _SOURCE_LINK_KINDS or not _static_source_resource(task["url"]):
                    return False
                with store.transaction():
                    return _skip_static_source(store, task)

            def complete_page(task, page):
                record_page(store, task, page)
                with store.transaction():
                    store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?",
                                     (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))

            processed = run_pending_pages(store, batch, deadline=deadline, progress=progress,
                                          cached_page=lambda task: _cached_page(store, task, config),
                                          completed=complete_page, concurrency=parallel,
                                          stop_after=stop_after, should_skip=skip_static)
            if stop_after is not None and processed >= stop_after:
                state = "paused"
        while not use_pool:
            _remaining(deadline)
            task = store.one("SELECT * FROM tasks WHERE batch_id=? AND state='pending' ORDER BY priority,id LIMIT 1", (batch_id,))
            if not task:
                break
            if task["kind"] in _SOURCE_LINK_KINDS and _static_source_resource(task["url"]):
                with store.transaction():
                    omitted = _skip_static_source(store, task)
                if omitted:
                    continue
            get_count = store.db.execute("SELECT COUNT(*) FROM http_calls WHERE batch_id=?", (batch_id,)).fetchone()[0]
            page = _cached_page(store, task, config)
            if page is None and get_count >= config["max_gets"]:
                raise BudgetExceeded("Budget GET du lot atteint")
            if task["attempts"] >= 2:
                with store.transaction():
                    store.db.execute("UPDATE tasks SET state='blocked',error='Plafond de tentatives atteint' WHERE id=?", (task["id"],))
                continue
            with store.transaction():
                store.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,updated_at=? WHERE id=?", (now(), task["id"]))
            progress("[%s] %s %s" % (batch_id, task["kind"], task["url"]))
            if page is None:
                page = collector(task["url"], seconds=min(config["task_seconds"], _remaining(deadline)),
                                 max_requests=min(18, config["max_gets"] - get_count),
                                 before_request=RequestReservation(str(store.path.resolve()), batch_id, task["id"]))
            record_page(store, task, page)
            processed += 1
            with store.transaction():
                store.db.execute("UPDATE batches SET elapsed_seconds=?,active_started_at=? WHERE id=?", (batch["elapsed_seconds"] + time.monotonic() - started, time.time(), batch_id))
            if stop_after is not None and processed >= stop_after:
                state = "paused"
                break
    except AccountRateDeferred as error:
        state = "paused"
        progress(str(error))
    except (BudgetExceeded, ProviderError) as error:
        state = "limited" if isinstance(error, BudgetExceeded) else "provider_error"
        progress(str(error))
    except BaseException:
        state = "interrupted"
        raise
    finally:
        with store.transaction():
            store.db.execute("UPDATE batches SET state=?,elapsed_seconds=?,active_started_at=NULL WHERE id=?", (state, batch["elapsed_seconds"] + time.monotonic() - started, batch_id))
    return store.summary(batch_id)
