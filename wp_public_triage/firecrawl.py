"""Firecrawl Search v2, restricted to discovery with the free credit allowance."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import http.client
import json
import multiprocessing
import signal
import ssl
import time

from .collection import normalize_url
from .dataforseo import ProviderError
from .storage import BudgetExceeded

API_HOST = "api.firecrawl.dev"
CREDIT_PATH = "/v2/team/credit-usage"
SEARCH_PATH = "/v2/search"
ACCOUNT_OPERATION = "firecrawl_credit_usage"
SEARCH_OPERATION = "firecrawl_search"
MAX_BYTES = 512 * 1024
MAX_FREE_CREDITS = 1000
DEFAULT_RESULTS = 30
MAX_RESULTS = 100
# Leave headroom under Firecrawl's free tier of ten searches per minute.
SEARCH_INTERVAL = 7


class FirecrawlError(ProviderError):
    def __init__(self, message, *, kind="response", indeterminate=False):
        super().__init__(message, indeterminate=indeterminate)
        self.kind = kind


class FirecrawlCadenceDeferred(Exception):
    def __init__(self, not_before):
        super().__init__("Cadence des recherches Firecrawl ; prochaine recherche différée")
        self.not_before = not_before


def credit_ceiling(limit):
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("Nombre de résultats Firecrawl entre 1 et 100 requis")
    return 2 * ((limit + 9) // 10)


def _request_worker(sender, key, method, path, payload, timeout):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    connection = http.client.HTTPSConnection(API_HOST, timeout=timeout, context=ssl.create_default_context())
    try:
        # Fixed origin, no redirects and no environment proxy.
        connection.request(method, path, body=payload, headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json",
            "Accept": "application/json", "Accept-Encoding": "identity",
        })
        response = connection.getresponse()
        status = response.status
        body = b""
        if status == 200 and response.getheader("Content-Encoding", "identity").lower() in {"identity", ""}:
            body = response.read(MAX_BYTES + 1)
        sender.send_bytes(str(status).encode("ascii") + b"\n" + body)
    except Exception:
        # Exceptions from the transport may contain sensitive request details.
        pass
    finally:
        connection.close()
        sender.close()


class FirecrawlClient:
    def __init__(self, key):
        if not isinstance(key, str) or not key or not all(33 <= ord(char) <= 126 for char in key):
            raise FirecrawlError("Clé Firecrawl invalide", kind="access")
        self._key = key

    def _request(self, method, path, deadline, payload=None):
        timeout = min(25.0, deadline - time.monotonic())
        if timeout <= 0:
            raise BudgetExceeded("Durée du lot atteinte avant l’appel Firecrawl")
        payload = json.dumps(payload).encode() if payload is not None else None
        context = multiprocessing.get_context("fork")
        receiver, sender = context.Pipe(duplex=False)
        child = context.Process(target=_request_worker,
                                args=(sender, self._key, method, path, payload, timeout), daemon=True)
        sent = method == "POST"
        try:
            child.start()
            sender.close()
            if not receiver.poll(timeout):
                raise FirecrawlError("Échéance de l’appel Firecrawl atteinte", kind="timeout", indeterminate=sent)
            packet = receiver.recv_bytes(MAX_BYTES + 128)
        except (EOFError, OSError):
            raise FirecrawlError("Connexion Firecrawl interrompue", kind="network", indeterminate=sent) from None
        finally:
            receiver.close()
            sender.close()
            if child.pid is not None:
                if child.is_alive():
                    child.terminate()
                child.join(timeout=0.25)
                if child.is_alive():
                    child.kill()
                    child.join()
            child.close()
        prefix, _, body = packet.partition(b"\n")
        status = int(prefix)
        if status != 200:
            kind = {401: "access", 403: "access", 402: "quota", 429: "rate"}.get(status, "http")
            labels = {"access": "Accès Firecrawl refusé", "quota": "Quota Firecrawl refusé",
                      "rate": "Cadence Firecrawl refusée", "http": "Échec de l’appel Firecrawl"}
            raise FirecrawlError(f"{labels[kind]} (HTTP {status})", kind=kind,
                                 indeterminate=sent and status not in {400, 401, 402, 403, 404, 405, 422, 429})
        try:
            value = json.loads(body) if len(body) <= MAX_BYTES else None
        except (ValueError, RecursionError):
            value = None
        if not isinstance(value, dict) or value.get("success") is not True:
            raise FirecrawlError("Réponse Firecrawl inexploitable", indeterminate=sent)
        return value

    def balance(self, deadline):
        data = self._request("GET", CREDIT_PATH, deadline).get("data")
        if not isinstance(data, dict):
            raise FirecrawlError("Solde Firecrawl invalide")
        plan, remaining = data.get("planCredits"), data.get("remainingCredits")
        if type(plan) is not int or type(remaining) is not int:
            raise FirecrawlError("Allocation Firecrawl indéterminée ; recherche suspendue")
        if not 1 <= plan <= MAX_FREE_CREDITS:
            raise FirecrawlError("Allocation du compte hors des bornes du forfait gratuit", kind="quota")
        return max(0, min(remaining, plan))

    def search(self, query, limit, deadline):
        reserved = credit_ceiling(limit)
        timeout_ms = max(1000, min(20000, int((deadline - time.monotonic() - 0.5) * 1000)))
        response = self._request("POST", SEARCH_PATH, deadline, {
            "query": query, "sources": ["web"], "country": "FR",
            "safe": True, "limit": limit, "timeout": timeout_ms,
        })
        data = response.get("data")
        web = data.get("web") if isinstance(data, dict) else None
        used = response.get("creditsUsed")
        if (not isinstance(web, list) or len(web) > limit
                or used is not None and (type(used) is not int or not 0 <= used <= reserved)):
            raise FirecrawlError("Résultats ou coût Firecrawl hors contrat", indeterminate=True)
        items = []
        for rank, entry in enumerate(web, 1):
            url = entry.get("url") if isinstance(entry, dict) else None
            if (not isinstance(url, str) or len(url) > 2048 or not url.startswith(("https://", "http://"))
                    or url != url.strip() or self._key in url):
                continue
            try:
                normalize_url(url)
            except (ValueError, UnicodeError):
                continue
            title = entry.get("title")
            title = title.replace(self._key, "[masqué]")[:300] if isinstance(title, str) else ""
            # The exact URL and bounded title preserve attribution. Page bodies
            # and search snippets are not used as evidence about the site.
            items.append({"url": url, "title": title, "rank": rank, "type": "organic"})
        return {"items": items, "credits_reserved": reserved, "credits_used": used,
                "result_count": len(web), "cost_usd": "0"}


def search_config(batch):
    config = batch["config"]
    if config.get("search_provider") != "firecrawl" or batch["source"] not in {"firecrawl", "business"}:
        raise ValueError("Le lot n’utilise pas Firecrawl Search")
    limit = config.get("firecrawl_result_limit")
    credit_ceiling(limit)
    queries = config.get("queries")
    if (not isinstance(queries, list) or len(queries) != 1 or not isinstance(queries[0], str)
            or not 1 <= len(queries[0]) <= 500 or any(ord(char) < 32 for char in queries[0])):
        raise ValueError("Une requête Firecrawl valide par lot est requise")
    return queries[0], limit


def _receipt(store, batch_id, query):
    return store.one("SELECT * FROM api_calls WHERE batch_id=? AND operation=? AND query=?",
                     (batch_id, SEARCH_OPERATION, query))


def campaign_credits(store, batch_ids):
    if not batch_ids:
        return {"confirmed": 0, "reserved": 0}
    placeholders = ",".join("?" for _ in batch_ids)
    calls = store.rows(f"""SELECT json_extract(a.result_json, '$.credits_used') AS used,
            json_extract(b.config_json, '$.firecrawl_result_limit') AS result_limit
        FROM api_calls a JOIN batches b ON a.batch_id=b.id
        WHERE a.operation=? AND a.batch_id IN ({placeholders})""", (SEARCH_OPERATION, *batch_ids))
    return {"confirmed": sum(call["used"] for call in calls if call["used"] is not None),
            "reserved": sum(credit_ceiling(call["result_limit"]) for call in calls if call["used"] is None)}


def _materialize(store, batch_id, query, receipt):
    for item in json.loads(receipt["result_json"])["items"]:
        store.add_discovery(batch_id, "firecrawl", query, item, receipt["id"], observed_at=receipt["created_at"])


def load_discoveries(store, batch):
    query, _ = search_config(batch)
    receipt = _receipt(store, batch["id"], query)
    if receipt is None or receipt["state"] != "done":
        raise FirecrawlError("Recherche Firecrawl à préparer dans la file", kind="receipt")
    with store.transaction():
        _materialize(store, batch["id"], query, receipt)


def prepare_search(store, batch, deadline, *, should_continue):
    from .provider_settings import firecrawl_credentials, check_operator_api

    batch_id = batch["id"]
    query, limit = search_config(batch)
    previous = _receipt(store, batch_id, query)
    if previous:
        if previous["state"] != "done":
            raise FirecrawlError("Recherche Firecrawl précédente non aboutie ; aucune répétition automatique",
                                 kind="receipt", indeterminate=previous["state"] in {"running", "indeterminate"})
        with store.transaction():
            _materialize(store, batch_id, query, previous)
        result = json.loads(previous["result_json"])
        return {"credits_reserved": result["credits_reserved"], "credits_used": result["credits_used"]}

    clock = datetime.now(timezone.utc)
    last = store.one("SELECT created_at FROM api_calls WHERE operation=? ORDER BY id DESC LIMIT 1", (SEARCH_OPERATION,))
    if last:
        due = datetime.fromisoformat(last["created_at"]) + timedelta(seconds=SEARCH_INTERVAL)
        if due > clock:
            raise FirecrawlCadenceDeferred(due.isoformat())
    if not should_continue():
        return None

    estimate = credit_ceiling(limit)
    with store.transaction():
        check_operator_api(store, 0, new_call=True, calls_needed=2)
        if store.api_totals()["calls"] + 2 > store.api_call_limit(batch_id):
            raise BudgetExceeded("Deux appels disponibles sont nécessaires pour le solde et la recherche Firecrawl")
        try:
            client = FirecrawlClient(firecrawl_credentials(store.path))
        except ProviderError as error:
            raise FirecrawlError(str(error), kind="access") from None
        check = store.one("SELECT COUNT(*) AS n FROM api_calls WHERE batch_id=? AND operation=?", (batch_id, ACCOUNT_OPERATION))
        account, _ = store.reserve_api(batch_id, ACCOUNT_OPERATION, str(check["n"] + 1), "0")
    try:
        available = client.balance(deadline)
    except FirecrawlError as error:
        store.finish_api(account["id"], error=str(error), reported_cost="0")
        raise
    # The account response stays out of the corpus and agent exports.
    store.finish_api(account["id"], result={"cost_usd": "0"})
    if available < estimate:
        raise FirecrawlError("Crédits Firecrawl insuffisants pour le maximum demandé", kind="quota")
    if not should_continue():
        return None
    if deadline - time.monotonic() < 1:
        raise BudgetExceeded("Durée du lot atteinte avant la recherche Firecrawl")
    call, fresh = store.reserve_api(batch_id, SEARCH_OPERATION, query, "0")
    if not fresh:
        raise FirecrawlError("Recherche Firecrawl déjà réservée", kind="receipt", indeterminate=True)
    try:
        result = client.search(query, limit, deadline)
    except FirecrawlError as error:
        store.finish_api(call["id"], error=str(error), indeterminate=error.indeterminate, reported_cost="0")
        raise
    with store.transaction():
        store.finish_api(call["id"], result=result)
        _materialize(store, batch_id, query, {**call, "result_json": json.dumps(result)})
    return {"credits_reserved": result["credits_reserved"], "credits_used": result["credits_used"]}
