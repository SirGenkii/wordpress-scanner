"""Small, bounded DataForSEO adapter; budgeting belongs to the persistent runner.

Only the fixed HTTPS API host and the explicit endpoints below are available. Calls are never
retried: a paid request whose response is lost must be recorded as indeterminate.
Credentials and unfiltered account responses must never enter reports or logs.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import http.client
import ipaddress
import json
import multiprocessing
import os
from pathlib import Path
import re
import ssl
from typing import Mapping
from urllib.parse import parse_qs, urlsplit, urlunsplit
from datetime import datetime, timezone

API_HOST = "api.dataforseo.com"
ACCOUNT_PATH = "/v3/appendix/user_data"
SEARCH_PATH = "/v3/serp/google/organic/live/advanced"
SEARCH_COST_USD = Decimal("0.002")
TASK_POST_PATH = "/v3/serp/google/organic/task_post"
TASK_GET_PREFIX = "/v3/serp/google/organic/task_get/advanced/"
TASKS_READY_PATH = "/v3/serp/google/organic/tasks_ready"
BUSINESS_LISTINGS_PATH = "/v3/business_data/business_listings/search/live"
DOMAINS_BY_TECHNOLOGY_PATH = "/v3/domain_analytics/technologies/domains_by_technology/live"
DATABASE_MAX_RESULTS = 100
STANDARD_SEARCH_COST_USD = Decimal("0.0006")
FIXED_FR_PRESET = "undefined_key_fr"
FIXED_FR_QUERY = '"Undefined array key" "wp-content" site:.fr'
TASK_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
MAX_BYTES = 1024 * 1024


class ProviderError(Exception):
    """A safe-to-display error without a server body, credentials or headers."""

    def __init__(self, message: str, *, indeterminate: bool = False,
                 reported_cost: str | None = None):
        super().__init__(message)
        self.indeterminate = indeterminate
        self.reported_cost = reported_cost


def standard_search_cost(preset=None):
    """One explicit paid-operator probe; all historical tasks retain their cap."""
    if preset is None:
        return STANDARD_SEARCH_COST_USD
    if not isinstance(preset, str) or preset != FIXED_FR_PRESET:
        raise ProviderError("Preset de recherche Standard non reconnu.")
    return Decimal("0.003")


def database_search_cost(source, limit=50):
    """Reserve the complete requested result count, including unusable records."""
    if type(limit) is not int or not 1 <= limit <= DATABASE_MAX_RESULTS:
        raise ProviderError("Nombre de résultats entre 1 et 100 requis.")
    if source == "business_listings":
        per_item = Decimal("0.00036")
    elif source == "technology":
        per_item = Decimal("0.0012")
    else:
        raise ProviderError("Source de base DataForSEO inconnue.")
    return Decimal("0.012") + limit * per_item


def _check_preset_keyword(task, preset, *, reported_cost, indeterminate=False):
    if preset is None:
        return
    data = task.get("data")
    results = task.get("result")
    if results is not None and not isinstance(results, list):
        raise ProviderError("Structure de résultat Standard invalide.", reported_cost=reported_cost,
                            indeterminate=indeterminate)
    sources = ([data] if isinstance(data, dict) else []) + (results or [])
    for source in sources:
        if isinstance(source, dict) and source.get("keyword") is not None and source["keyword"] != FIXED_FR_QUERY:
            raise ProviderError("Mot-clé retourné incohérent avec le preset Standard.",
                                reported_cost=reported_cost, indeterminate=indeterminate)


@dataclass(frozen=True, repr=False)
class Credentials:
    login: str
    password: str

    def __repr__(self):
        return "Credentials(<redacted>)"


def load_credentials(path: str | Path, *, environ: Mapping[str, str] | None = None) -> Credentials:
    """Read two inert dotenv values, optionally overridden by environment values.

    No interpolation, command execution, shell sourcing or escape interpretation is
    performed. Values may be enclosed in matching single or double quotes. Unknown
    keys are ignored; duplicate credential keys are rejected rather than guessed.
    """
    environment = os.environ if environ is None else environ
    keys = {"DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"}
    values: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    except (OSError, UnicodeError):
        raise ProviderError("Configuration API illisible.") from None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        key = key.strip()
        if key not in keys:
            continue
        if not separator or key in values:
            raise ProviderError("Configuration API invalide ou clé répétée.")
        value = value.strip()
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ProviderError("Guillemets de configuration API incomplets.")
            value = value[1:-1]
        values[key] = value
    for key in keys:
        if key in environment:
            values[key] = environment[key]
    login, password = (values.get(key, "") for key in ("DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"))
    if not login or not password or ":" in login or any(re.search(r"[\x00-\x1f\x7f]", v) for v in (login, password)):
        raise ProviderError("Identifiant API et mot de passe API valides requis.")
    return Credentials(login, password)


def _money(value, *, allow_negative=False) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid money")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("invalid money") from None
    if not amount.is_finite() or (amount < 0 and not allow_negative):
        raise ValueError("invalid money")
    return amount


def _status_code(value) -> str:
    """Only a bounded numeric diagnostic, never a server-controlled message."""
    return str(value) if isinstance(value, int) and not isinstance(value, bool) and 10000 <= value <= 99999 else "inconnu"


def _http_request(credentials: Credentials, method: str, path: str,
                  payload: list | None, timeout: float) -> tuple[int, bytes]:
    """One TLS request. http.client does not follow redirects or use proxy env vars."""
    allowed = (method, path) in {("GET", ACCOUNT_PATH), ("POST", SEARCH_PATH),
                                 ("POST", TASK_POST_PATH), ("GET", TASKS_READY_PATH),
                                 ("POST", BUSINESS_LISTINGS_PATH), ("POST", DOMAINS_BY_TECHNOLOGY_PATH)}
    allowed |= method == "GET" and path.startswith(TASK_GET_PREFIX) and bool(TASK_ID.fullmatch(path[len(TASK_GET_PREFIX):]))
    if not allowed:
        raise ProviderError("Endpoint API non autorisé.")
    token = base64.b64encode((credentials.login + ":" + credentials.password).encode("utf-8")).decode("ascii")
    headers = {"Authorization": "Basic " + token, "Accept": "application/json",
               "Accept-Encoding": "identity", "Content-Type": "application/json"}
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    connection = http.client.HTTPSConnection(API_HOST, timeout=timeout, context=ssl.create_default_context())
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        content = response.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise ProviderError("Réponse API trop volumineuse.", indeterminate=method == "POST")
        if response.getheader("Content-Encoding", "identity").lower() not in {"", "identity"}:
            raise ProviderError("Réponse API compressée non prise en charge.", indeterminate=method == "POST")
        return response.status, content
    finally:
        connection.close()


def _request_worker(sender, credentials, method, path, payload, timeout):
    try:
        status, body = _http_request(credentials, method, path, payload, timeout)
        sender.send_bytes(str(status).encode("ascii") + b"\n" + body)
    except ProviderError as error:
        sender.send_bytes(b"error\n" + json.dumps({"message": str(error), "indeterminate": error.indeterminate}).encode())
    except BaseException:
        # Network libraries can include request URLs/headers in exceptions. Never
        # pass those exception objects or their strings across the process boundary.
        sender.send_bytes(b"error\n" + json.dumps({"message": "Appel API interrompu ou indisponible.",
                                                   "indeterminate": method == "POST"}).encode())
    finally:
        sender.close()


class DataForSEOClient:
    def __init__(self, credentials: Credentials, timeout: float = 30):
        if not isinstance(credentials, Credentials) or not credentials.login or not credentials.password:
            raise ProviderError("Identifiants API requis.")
        if not isinstance(timeout, (float, int)) or not 0 < timeout <= 60:
            raise ValueError("timeout must be between 0 and 60 seconds")
        self.credentials, self.timeout = credentials, float(timeout)

    def _request(self, method: str, path: str, payload: list | None = None) -> dict:
        """A hard deadline covers DNS, TLS, response headers and a slow body.

        The local Linux runner uses fork so a child may be killed even while libc
        DNS resolution blocks. The parent drains the pipe before joining: a full
        response does not deadlock on the pipe's small OS buffer.
        """
        if "fork" not in multiprocessing.get_all_start_methods():
            raise ProviderError("Cet adaptateur borné nécessite un système avec fork.")
        context = multiprocessing.get_context("fork")
        reader, writer = context.Pipe(duplex=False)
        worker = context.Process(target=_request_worker,
                                 args=(writer, self.credentials, method, path, payload, self.timeout), daemon=True)
        try:
            worker.start()
            writer.close()
            if not reader.poll(self.timeout):
                raise ProviderError("Échéance globale de l'appel API atteinte.", indeterminate=method == "POST")
            try:
                packet = reader.recv_bytes(MAX_BYTES + 4096)
            except (EOFError, OSError):
                raise ProviderError("Réponse API interrompue.", indeterminate=method == "POST") from None
            prefix, separator, body = packet.partition(b"\n")
            if not separator:
                raise ProviderError("Réponse API illisible.", indeterminate=method == "POST")
            if prefix == b"error":
                error = json.loads(body)
                raise ProviderError(error["message"], indeterminate=error["indeterminate"])
            try:
                status = int(prefix)
            except ValueError:
                raise ProviderError("Réponse API illisible.", indeterminate=method == "POST") from None
            if status != 200:
                code = None
                try:
                    error_document = json.loads(body)
                    candidate = error_document.get("status_code") if isinstance(error_document, dict) else None
                    if isinstance(candidate, int) and not isinstance(candidate, bool) and 10000 <= candidate <= 99999:
                        code = candidate
                except (ValueError, UnicodeError, RecursionError):
                    pass
                details = "HTTP %s" % status
                if code is not None:
                    details += "; code API %s" % code
                raise ProviderError("Échec HTTP de l'appel DataForSEO (%s)." % details,
                                    indeterminate=method == "POST" and status not in {400, 401, 402, 403, 404, 405, 422, 429})
            try:
                document = json.loads(body, parse_float=Decimal)
            except (ValueError, UnicodeError, RecursionError):
                raise ProviderError("Réponse JSON API illisible.", indeterminate=method == "POST") from None
            if not isinstance(document, dict):
                raise ProviderError("Structure JSON API invalide.", indeterminate=method == "POST")
            return document
        finally:
            reader.close()
            writer.close()
            if worker.pid is not None:
                if worker.is_alive():
                    worker.terminate()
                worker.join(timeout=1)
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=1)
                worker.close()

    def _redact(self, value: str) -> str:
        token = base64.b64encode((self.credentials.login + ":" + self.credentials.password).encode()).decode()
        for secret in (token, self.credentials.password, self.credentials.login):
            value = value.replace(secret, "[redacted]")
        return value

    def _text(self, value, limit=4000) -> str:
        return self._redact(value)[:limit] if isinstance(value, str) else ""

    @staticmethod
    def _validate(document: dict, max_cost: Decimal, *, accepted_statuses=(20000,),
                  require_result=True) -> tuple[dict, Decimal]:
        try:
            cost = _money(document.get("cost"))
        except ValueError:
            raise ProviderError("Coût API absent ou invalide.", indeterminate=max_cost != 0) from None
        reported = str(cost)
        if cost > max_cost:
            raise ProviderError("Coût API supérieur au montant réservé ; arrêter le lot.",
                                indeterminate=False, reported_cost=reported)
        tasks = document.get("tasks")
        if document.get("status_code") != 20000 or not isinstance(tasks, list) or len(tasks) != 1:
            raise ProviderError("Appel DataForSEO refusé ou structure de tâche invalide (code API %s)." % _status_code(document.get("status_code")), reported_cost=reported)
        task = tasks[0]
        if not isinstance(task, dict):
            raise ProviderError("Structure de tâche API invalide.", reported_cost=reported)
        try:
            task_cost = _money(task.get("cost"))
        except ValueError:
            raise ProviderError("Coût de tâche API absent ou invalide.", indeterminate=max_cost != 0,
                                reported_cost=reported) from None
        if task_cost != cost:
            raise ProviderError("Coûts API incohérents ; arrêter le lot.", reported_cost=str(max(task_cost, cost)))
        if task.get("status_code") not in accepted_statuses:
            raise ProviderError("Tâche DataForSEO non aboutie (code API %s)." % _status_code(task.get("status_code")), reported_cost=reported)
        if require_result and not isinstance(task.get("result"), list):
            raise ProviderError("Résultat de tâche API absent ou invalide (code API %s)." % _status_code(task.get("status_code")), reported_cost=reported)
        return task, cost

    @staticmethod
    def _numeric_limits(value, depth=0):
        """Return numeric limits only, never user or credential metadata."""
        if depth > 10:
            return {}
        if isinstance(value, dict):
            return {str(key)[:100]: DataForSEOClient._numeric_limits(child, depth + 1)
                    for key, child in list(value.items())[:100] if isinstance(child, (dict, int, float, Decimal)) and not isinstance(child, bool)}
        try:
            return str(_money(value))
        except ValueError:
            return None

    def account(self) -> dict:
        task, cost = self._validate(self._request("GET", ACCOUNT_PATH), Decimal("0"))
        if not task["result"] or not isinstance(task["result"][0], dict):
            raise ProviderError("Données de compte API absentes.", reported_cost=str(cost))
        account = task["result"][0]
        money = account.get("money")
        rates = account.get("rates")
        if not isinstance(money, dict) or not isinstance(rates, dict):
            raise ProviderError("Données de compte API incomplètes.", reported_cost=str(cost))
        try:
            balance = _money(money.get("balance"), allow_negative=True)
        except (ValueError, AttributeError):
            raise ProviderError("Solde API absent ou invalide.", reported_cost=str(cost)) from None
        return {"cost_usd": str(cost), "request_id": self._text(task.get("id"), 200),
                "balance_usd": str(balance),
                "rate_limits": self._numeric_limits(rates.get("limits", {})),
                "cost_limits": self._numeric_limits(money.get("limits", {}))}

    @staticmethod
    def _search_payload(query: str, city: str, country: str, language: str, *, append_city: bool = True, preset=None) -> list:
        if type(append_city) is not bool:
            raise ProviderError("Le choix d'ajout de ville doit être booléen.")
        for text in (query, city, country, language):
            if not isinstance(text, str) or not text.strip() or re.search(r"[\x00-\x1f\x7f]", text):
                raise ProviderError("Paramètres de recherche invalides.")
        if preset is not None:
            standard_search_cost(preset)
            if query != FIXED_FR_QUERY or append_city is not False:
                raise ProviderError("Le preset exige son mot-clé exact sans ajout de ville.")
        if len(query) > 512 or (":" in query and preset is None):
            raise ProviderError("Requête trop longue ou opérateur de recherche non autorisé.")
        # Country targeting plus an explicit city in each query avoids relying on an
        # unverified provider-specific city label. This is a requested search zone,
        # never evidence that a returned agency is physically established there.
        keyword = query if not append_city or city.casefold() in query.casefold() else query + " " + city
        return [{"keyword": keyword, "location_name": country,
                 "language_code": language, "device": "desktop", "depth": 10}]

    def _search_result(self, task: dict, *, cost: Decimal, payload=None) -> dict:
        if not task.get("result") and task.get("status_code") != 40102:
            raise ProviderError("Résultat de recherche API absent.", reported_cost=str(cost))
        items = []
        results = []
        for result in task.get("result") or []:
            if not isinstance(result, dict):
                raise ProviderError("Résultats de recherche API invalides.", reported_cost=str(cost))
            raw_items = result.get("items")
            if raw_items is None and task.get("status_code") == 40102:
                raw_items = []
            if not isinstance(raw_items, list):
                raise ProviderError("Résultats de recherche API invalides.", reported_cost=str(cost))
            results.append({key: self._text(result.get(key), 1000)
                            for key in ("datetime", "check_url", "keyword", "se_domain")})
            for item in raw_items:
                if not isinstance(item, dict) or item.get("type") != "organic":
                    continue
                url = self._text(item.get("url"), 8192)
                try:
                    parsed = urlsplit(url)
                    valid_url = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and parsed.username is None and parsed.password is None
                except ValueError:
                    valid_url = False
                if not valid_url or re.search(r"[\x00-\x20\x7f]", url):
                    continue
                rank = item.get("rank_group")
                redirect = bool(re.fullmatch(r"(?:www\.)?google\.[a-z.]+", parsed.hostname.lower())
                                and parsed.path.rstrip("/") in {"/goto", "/url"})
                items.append({"url": url, "title": self._text(item.get("title")),
                              "description": self._text(item.get("description")),
                              "domain": self._text(item.get("domain"), 1000),
                              "breadcrumb": self._text(item.get("breadcrumb"), 2000),
                              "resolution_state": "unresolved_redirect" if redirect else "direct_url",
                              "rank": rank if isinstance(rank, int) and not isinstance(rank, bool) and rank > 0 else None,
                              "type": "organic"})
        request_id = self._text(task.get("id"), 200)
        return {"state": "done", "cost_usd": str(cost), "request_id": request_id, "items": items,
                "provider_status_code": task.get("status_code"),
                "payload": {"request": payload, "request_id": request_id,
                            "results": results, "items": items, "cost_usd": str(cost),
                            "provider_status_code": task.get("status_code")}}

    def search(self, query: str, city: str = "Lyon", country: str = "France", language: str = "fr", *, append_city: bool = True) -> dict:
        """One Live request. Intermediary Google URLs remain unresolved evidence."""
        payload = self._search_payload(query, city, country, language, append_city=append_city)
        task, cost = self._validate(self._request("POST", SEARCH_PATH, payload), SEARCH_COST_USD,
                                    accepted_statuses=(20000, 40102), require_result=False)
        return self._search_result(task, cost=cost, payload=payload)

    def submit_search(self, query: str, city: str = "Lyon", country: str = "France", language: str = "fr", *, append_city: bool = True, preset=None) -> dict:
        """Submit one normal-priority Standard task; never poll or resubmit it.

        Normal priority retains its USD 0.0006 cap; the exact fixed .fr probe
        reserves USD 0.003. The runner reserves BEFORE calling this method and
        persists the returned task ID before any polling.
        """
        payload = self._search_payload(query, city, country, language, append_city=append_city, preset=preset)
        payload[0].update(priority=1, resolve_goto_urls=True)
        task, cost = self._validate(self._request("POST", TASK_POST_PATH, payload), standard_search_cost(preset),
                                    accepted_statuses=(20100,), require_result=False)
        _check_preset_keyword(task, preset, reported_cost=str(cost), indeterminate=True)
        task_id = task.get("id")
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ProviderError("Identifiant de tâche soumise absent ou invalide.", indeterminate=True,
                                reported_cost=str(cost))
        return {"state": "submitted", "cost_usd": str(cost), "request_id": task_id, "task_id": task_id,
                "payload": {"request": payload, "request_id": task_id, "task_id": task_id,
                            "provider_status_code": 20100, "cost_usd": str(cost)}}

    def get_search(self, task_id: str, *, preset=None) -> dict:
        """Read one task once; retrieval is free, even if JSON repeats its old cost.

        DataForSEO's task_get examples include the original task cost in the
        response. Keep that as provenance, not as another charge to the ledger.
        Only this adapter's bounded normal-priority first-page tasks are supported.
        """
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ProviderError("Identifiant de tâche API invalide.", reported_cost="0")
        max_cost = standard_search_cost(preset)
        document = self._request("GET", TASK_GET_PREFIX + task_id)
        try:
            # Unlike a POST, task_get may report top-level zero and task-level
            # original cost; validate both separately rather than equating them.
            reported = _money(document.get("cost"))
            tasks = document.get("tasks")
            if reported > max_cost:
                raise ValueError
            if document.get("status_code") != 20000 or not isinstance(tasks, list) or len(tasks) != 1:
                raise ProviderError("Lecture de tâche refusée (code API %s)." % _status_code(document.get("status_code")), reported_cost="0")
            task = tasks[0]
            if not isinstance(task, dict) or task.get("id") != task_id:
                raise ProviderError("Identité de tâche retournée incohérente.", reported_cost="0")
            original_cost = _money(task.get("cost"))
            if original_cost > max_cost:
                raise ValueError
        except ValueError:
            raise ProviderError("Coût de tâche récupérée absent, invalide ou inattendu.", reported_cost="0") from None
        _check_preset_keyword(task, preset, reported_cost="0")
        code = task.get("status_code")
        base = {"cost_usd": "0", "request_id": task_id, "task_id": task_id,
                "task_cost_usd": str(original_cost), "provider_reported_cost": str(reported),
                "provider_status_code": code}
        if code in {40601, 40602}:
            return {**base, "state": "pending", "items": [], "payload": {**base, "state": "pending"}}
        if code not in {20000, 40102}:
            raise ProviderError("Tâche DataForSEO non aboutie (code API %s)." % _status_code(code), reported_cost="0")
        result = self._search_result(task, cost=Decimal("0"))
        result.update(base)
        result["payload"].update({key: value for key, value in base.items() if key != "cost_usd"})
        return result

    def pending_tasks_ready(self) -> dict:
        """List ready task IDs once. Returned endpoint URLs are never followed."""
        task, cost = self._validate(self._request("GET", TASKS_READY_PATH), Decimal("0"), require_result=False)
        results = task.get("result")
        if results is None and task.get("result_count") == 0:
            results = []
        if not isinstance(results, list):
            raise ProviderError("Liste de tâches prêtes invalide.", reported_cost="0")
        ids = []
        for item in results:
            task_id = item.get("id") if isinstance(item, dict) else None
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ProviderError("Identifiant de tâche prête invalide.", reported_cost="0")
            if task_id not in ids:
                ids.append(task_id)
        return {"cost_usd": str(cost), "request_id": self._text(task.get("id"), 200), "task_ids": ids,
                "payload": {"task_ids": ids, "provider_status_code": task.get("status_code")}}

    @staticmethod
    def _database_payload(source, selector, *, limit=50, country="FR"):
        """Finite first-page scopes, validated without account or network access."""
        database_search_cost(source, limit)
        if country != "FR":
            raise ProviderError("Cette collecte de bases est limitée à la France.")
        if source == "business_listings":
            if not isinstance(selector, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", selector):
                raise ProviderError("Identifiant de catégorie DataForSEO invalide.")
            return [{"categories": [selector], "filters": [["address_info.country_code", "=", country],
                     "and", ["url", "like", "http%"]],
                     "limit": limit}]
        # Use the catalog's canonical names with the documented `technologies`
        # selector. Its WordPress reverse-lookup example uses this exact case:
        # https://dataforseo.com/blog/website-technologies-with-domain-analytics-api
        names = {"wordpress": "WordPress", "woocommerce": "WooCommerce"}
        if not isinstance(selector, str) or selector not in names:
            raise ProviderError("Technologie WordPress ou WooCommerce requise.")
        return [{"technologies": [names[selector]],
                 "filters": ["country_iso_code", "=", country], "mode": "as_is",
                 "order_by": ["last_visited,desc"], "limit": limit}]

    def _database_clean(self, value):
        """Only generated request trees pass here; redact their string leaves."""
        if isinstance(value, dict):
            return {key: self._database_clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._database_clean(item) for item in value]
        return self._text(value, 8192) if isinstance(value, str) else value

    @staticmethod
    def _database_url(value):
        """Reject unsafe literal destinations without doing DNS during parsing.

        A hostname passing this syntax check is not proved public: the existing
        collector must still resolve and pin public IPs, enforce TLS and robots.
        """
        if not isinstance(value, str) or not value or len(value) > 8192 or re.search(r"[\x00-\x20\x7f]", value):
            return None
        try:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or parsed.username is not None or parsed.password is not None:
                return None
            host = (parsed.hostname or "").rstrip(".").lower()
            if not host or "%" in host or "\\" in host:
                return None
            port = 443 if parsed.scheme == "https" else 80
            if parsed.port not in {None, port}:
                return None
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                host = host.encode("idna").decode("ascii")
                labels = host.split(".")
                if (len(host) > 253 or len(labels) < 2
                        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
                        or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".test", ".invalid"))):
                    return None
            else:
                if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified
                        or isinstance(ip, ipaddress.IPv6Address) and (ip.ipv4_mapped or any(
                            ip in ipaddress.ip_network(prefix) for prefix in
                            ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")))):
                    return None
                host = str(ip)
            if any(key.lower() in {"action", "logout", "add-to-cart", "_wpnonce"}
                   for key in parse_qs(parsed.query, keep_blank_values=True)):
                return None
            return urlunsplit((parsed.scheme, "[" + host + "]" if ":" in host else host,
                               parsed.path or "/", parsed.query, ""))
        except (ValueError, UnicodeError):
            return None

    def _database_facts(self, source, selector, item):
        """A narrow public-data projection, never a current local CMS verdict."""
        fields = ("title", "original_title", "description", "category", "address", "phone", "cid",
                  "place_id", "check_url", "last_updated_time", "first_seen") if source == "business_listings" else (
                  "title", "description", "domain", "last_visited", "country_iso_code", "language_code",
                  "content_language_code")
        facts = {key: self._text(item[key], 2000 if key in {"title", "description", "address"} else 1000)
                 for key in fields if isinstance(item.get(key), str)}
        facts.update(requested_category=selector) if source == "business_listings" else facts.update(requested_technology=selector)
        if source == "business_listings":
            for key in ("category_ids", "additional_categories"):
                if isinstance(item.get(key), list):
                    facts[key] = [self._text(value, 200) for value in item[key][:30] if isinstance(value, str)]
            if isinstance(item.get("address_info"), dict):
                facts["address_info"] = {key: self._text(item["address_info"][key], 1000)
                    for key in ("borough", "address", "city", "zip", "region", "country_code")
                    if isinstance(item["address_info"].get(key), str)}
            if isinstance(item.get("contact_info"), list):
                facts["contact_info"] = [{key: self._text(contact[key], 1000)
                    for key in ("type", "value", "source") if isinstance(contact.get(key), str)}
                    for contact in item["contact_info"][:20] if isinstance(contact, dict)]
        else:
            for key in ("phone_numbers", "emails"):
                if isinstance(item.get(key), list):
                    facts[key] = [self._text(value, 320) for value in item[key][:10] if isinstance(value, str)]
            technologies = item.get("technologies")
            if isinstance(technologies, dict):
                facts["technologies"] = {}
                for group, categories in {"content": ("cms", "blogs"), "sales": ("ecommerce",)}.items():
                    raw = technologies.get(group)
                    if isinstance(raw, dict):
                        clean = {category: [self._text(value, 200) for value in raw[category][:30] if isinstance(value, str)]
                                 for category in categories if isinstance(raw.get(category), list)}
                        if clean:
                            facts["technologies"][group] = clean
        return self._database_clean(facts)

    def _database_result(self, task, *, source, selector, payload, cost):
        reported = str(cost)
        request_id = task.get("id")
        if not isinstance(request_id, str) or not TASK_ID.fullmatch(request_id):
            raise ProviderError("Identifiant de tâche de base absent ou invalide.", reported_cost=reported)
        data = task.get("data")
        if data is not None:
            if not isinstance(data, dict) or any(key in data and data[key] != value for key, value in payload[0].items()):
                raise ProviderError("Portée retournée incohérente avec la recherche de base.", reported_cost=reported)
        results = task.get("result")
        if results is None and task.get("status_code") == 40102:
            results = []
        if not isinstance(results, list) or len(results) > 1:
            raise ProviderError("Structure de résultat de base invalide.", reported_cost=reported)
        raw_items, total = [], None
        for result in results:
            if not isinstance(result, dict):
                raise ProviderError("Structure de résultat de base invalide.", reported_cost=reported)
            count_key = "count" if source == "business_listings" else "items_count"
            candidates = result.get("items")
            # The documented counters establish an empty result independently
            # from an omitted/null collection. Do not infer this from false,
            # strings, missing counters or an otherwise successful status alone.
            explicit_empty = (type(result.get(count_key)) is int and result[count_key] == 0
                              and type(result.get("total_count")) is int and result["total_count"] == 0)
            if candidates is None and (task.get("status_code") == 40102 or explicit_empty):
                candidates = []
            if not isinstance(candidates, list) or len(candidates) > payload[0]["limit"]:
                raise ProviderError("Nombre ou structure des éléments de base invalide.", reported_cost=reported)
            if count_key in result and (type(result[count_key]) is not int or result[count_key] != len(candidates)):
                raise ProviderError("Comptage des résultats de base incohérent.", reported_cost=reported)
            if "total_count" in result:
                if type(result["total_count"]) is not int or result["total_count"] < len(candidates):
                    raise ProviderError("Total des résultats de base invalide.", reported_cost=reported)
                total = result["total_count"]
            raw_items.extend(candidates)
        items, by_url, excluded = [], {}, []
        received = datetime.now(timezone.utc).isoformat(timespec="seconds")
        expected_type = "business_listing" if source == "business_listings" else "domain_technology_item"
        for rank, item in enumerate(raw_items, 1):
            if not isinstance(item, dict) or item.get("type") != expected_type:
                raise ProviderError("Type de résultat de base inattendu.", reported_cost=reported)
            facts = self._database_facts(source, selector, item)
            if source == "business_listings":
                raw_url = self._text(item.get("url"), 8192)
            else:
                domain = self._text(item.get("domain"), 253)
                # The provider returns a domain, not an observed scheme or URL.
                raw_url = "https://" + domain + "/" if domain and not re.search(r"[:/?#@]", domain) else ""
                facts["entry_url_policy"] = "https_root_from_provider_domain"
            url = self._database_url(raw_url)
            if url is None:
                excluded.append({"rank": rank, "reason": "URL absente ou non admissible avant visite", "provider_evidence": facts})
                continue
            facts["source_url"] = raw_url
            if url in by_url:
                by_url[url]["provider_evidence"]["records"].append(facts)
                continue
            record = {"url": url, "title": self._text(item.get("title"), 2000),
                      "description": self._text(item.get("description"), 2000),
                      "domain": urlsplit(url).hostname, "rank": rank, "type": "organic",
                      "resolution_state": "direct_url", "provider_evidence": {
                          "source": "dataforseo_" + ("business_listings" if source == "business_listings" else "domains_by_technology"),
                          "request_id": self._text(request_id, 200), "received_at": received,
                          "requested_country": "FR", "classification_only": True, "records": [facts]}}
            items.append(record)
            by_url[url] = record
        clean_payload = {"request": self._database_clean(payload), "request_id": self._text(request_id, 200),
            "cost_usd": reported, "provider_status_code": task.get("status_code"), "items": items,
            "source": source, "received_at": received, "returned_count": len(raw_items), "eligible_count": len(items),
            "excluded_items": excluded, "total_count": total,
            "more_results_available": total > len(raw_items) if total is not None else None}
        return {"state": "done", "cost_usd": reported, "request_id": self._text(request_id, 200), "items": items,
                "provider_status_code": task.get("status_code"), "payload": clean_payload}

    def business_listings(self, category, *, limit=50, country="FR"):
        """One paid first-page category lookup; never retry or paginate implicitly."""
        payload = self._database_payload("business_listings", category, limit=limit, country=country)
        task, cost = self._validate(self._request("POST", BUSINESS_LISTINGS_PATH, payload),
            database_search_cost("business_listings", limit), accepted_statuses=(20000, 40102), require_result=False)
        return self._database_result(task, source="business_listings", selector=category, payload=payload, cost=cost)

    def domains_by_technology(self, technology, *, limit=50, country="FR"):
        """Provider classification is a dated hint to qualify, never a CMS proof."""
        payload = self._database_payload("technology", technology, limit=limit, country=country)
        task, cost = self._validate(self._request("POST", DOMAINS_BY_TECHNOLOGY_PATH, payload),
            database_search_cost("technology", limit), accepted_statuses=(20000, 40102), require_result=False)
        return self._database_result(task, source="technology", selector=technology, payload=payload, cost=cost)
