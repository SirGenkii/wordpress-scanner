"""One isolated rendered page, with every allowed GET brokered by our transport.

The browser has a separate Linux network namespace and Chromium's sandbox. It
receives bounded responses through a JSON/pipe broker, never direct web access.
The optional Playwright environment is local; importing this module needs stdlib.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from .collection import CSS_ACCEPT, HTML_ACCEPT, SCRIPT_ACCEPT, MAX_BYTES, MAX_ROBOTS_ORIGINS, ROBOTS_CACHE_SECONDS, collect_page, host_key, normalize_url, origin, utcnow
from .technology import analyze_observation


RENDERER_VERSION = "browser-4"
MAX_RENDER_SECONDS = 60
MAX_RENDER_GETS = 80
MAX_RENDER_BYTES = 12 * 1024 * 1024
MAX_EVENTS = 160
MAX_MESSAGE = 10 * 1024 * 1024
MAX_SCREENSHOT = 6 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
_REFUSAL = re.compile(r"robots\.txt|challenge anti-robot|accès (?:interdit|limité)|refus HTTP (?:401|403|407|429|451)", re.I)


def _bounded(value, size=400):
    return str(value or "")[:size]


def _base_result(url, seconds, max_requests, max_bytes):
    return {"renderer_version": RENDERER_VERSION, "requested_url": url, "final_url": url, "observed_at": None,
            "state": "unavailable", "error": None, "browser_version": None,
            "isolation": {"network_namespace": False, "chromium_sandbox": False, "broker_only": True},
            "limits": {"seconds": seconds, "max_requests": max_requests, "max_bytes": max_bytes,
                       "robots_cache_seconds": ROBOTS_CACHE_SECONDS, "robots_cache_max_origins": MAX_ROBOTS_ORIGINS},
            "coverage": {"complete": False, "reasons": [], "policy_blocked": 0, "budget_blocked": 0, "refused": 0},
            "dom": {}, "page_errors": [], "console_errors": [], "resources": [], "screenshot": None,
            "limitations": ["Rendu daté d'une seule page ; aucune interaction ni diagnostic de compromission.",
                            "GET publics protégés uniquement, sans cookies ni authentification ; formulaires, frames, workers, popups et WebSockets bloqués.",
                            "Le blocage ou l'omission d'une ressource limite la couverture ; il ne démontre pas une panne.",
                            "Budgets d'octets de corps de réponse ; trafic TLS/HTTP et ressources non reçues ne sont pas mesurés."]}


class _Broker:
    """Network policy and byte/request accounting, outside the browser namespace."""
    def __init__(self, url, deadline, max_requests, max_bytes, collector, before_request):
        self.url, self.deadline = url, deadline
        self.max_requests, self.max_bytes = max_requests, max_bytes
        self.collector, self.before_request = collector, before_request
        self.requests = self.bytes_received = 0
        self.resources, self.cache, self.reasons = [], {}, []
        self.document_urls = {url}
        self.robots_cache = {}
        self.main_refused = False
        self.main_status = None
        self.observed_at = None
        self.final_url = url
        self.exhausted = False

    def _fact(self, message, decision, error=None, **facts):
        intent_at = utcnow() if decision == "policy_blocked" else None
        result = {"url": _bounded(message.get("url"), 4096), "method": _bounded(message.get("method"), 20),
                  "resource_type": _bounded(message.get("resource_type"), 30), "origin": message.get("origin"),
                  "is_main_frame": bool(message.get("is_main_frame")),
                  "status": None, "content_type": None, "bytes": 0, "sha256": None, "requests": 0,
                  "observed_at": intent_at, "requested_at": intent_at,
                  "decision": decision, "error": _bounded(error, 250) or None, **facts}
        if len(self.resources) < MAX_EVENTS:
            self.resources.append(result)
        elif "event_limit" not in self.reasons:
            self.reasons.append("event_limit")
        return result

    def event(self, message):
        self._fact(message, "policy_blocked", "Fonction ou flux non autorisé par cette inspection")

    def handle(self, message):
        if len(self.resources) >= MAX_EVENTS:
            self.reasons.append("event_limit")
            return {"abort": True, "decision": "budget_blocked"}
        try:
            url = normalize_url(message.get("url", ""))
            host = urlsplit(url).hostname or ""
            if host == "localhost" or host.endswith((".localhost", ".local")):
                raise ValueError
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                address = None
            if address is not None and not address.is_global:
                raise ValueError
        except (ValueError, UnicodeError, AttributeError):
            self._fact(message, "policy_blocked", "URL non HTTP(S), privée déclarée ou forme non autorisée")
            return {"abort": True, "decision": "policy_blocked"}
        kind, method = message.get("resource_type"), message.get("method")
        allowed_document = kind == "document" and message.get("is_main_frame") and url in self.document_urls
        allowed_resource = kind in {"stylesheet", "script", "image", "font"}
        allowed_xhr = kind in {"xhr", "fetch"} and origin(url) == origin(self.final_url)
        if method != "GET" or not (allowed_document or allowed_resource or allowed_xhr):
            self._fact(message, "policy_blocked", "Méthode, frame, navigation ou type de ressource hors périmètre")
            return {"abort": True, "decision": "policy_blocked"}
        if kind == "document" and not allowed_document:
            self._fact(message, "policy_blocked", "Navigation supplémentaire non autorisée")
            return {"abort": True, "decision": "policy_blocked"}
        cached = url in self.cache
        collection_expired = time.monotonic() >= self.deadline
        if not cached and (self.exhausted or self.requests >= self.max_requests or self.bytes_received >= self.max_bytes or collection_expired):
            error = "Fenêtre de collecte atteinte ; temps réservé à la capture" if collection_expired else "Budget de l'inspection atteint"
            self._fact(message, "budget_blocked", error)
            if collection_expired and "collection_deadline" not in self.reasons:
                self.reasons.append("collection_deadline")
            self.exhausted = True
            return {"abort": True, "decision": "budget_blocked"}
        if cached:
            page = self.cache[url]
        else:
            accept = HTML_ACCEPT if kind == "document" else CSS_ACCEPT if kind == "stylesheet" else SCRIPT_ACCEPT
            page = self.collector(url, seconds=min(30, max(0.01, self.deadline - time.monotonic())),
                                  max_requests=min(18, self.max_requests - self.requests),
                                  before_request=self.before_request, accept=accept, binary_body=True,
                                  max_bytes=self.max_bytes - self.bytes_received, robots_cache=self.robots_cache)
            # Private parser objects travel only inside our fork pipe. They are
            # neither renderer input, browser IPC, a DB field nor a global cache.
            snapshot = page.pop("_robots_cache", None)
            if isinstance(snapshot, dict):
                self.robots_cache = snapshot
            self.requests += int(page.get("requests") or 0)
            self.bytes_received += int(page.get("bytes_received") or len(page.get("body") or b""))
            self.cache[url] = page
        body = page.get("body")
        facts = {"status": page.get("status"), "content_type": _bounded(page.get("content_type"), 250),
                 "sha256": page.get("sha256"), "observed_at": page.get("fetched_at"),
                 "bytes": len(body) if isinstance(body, bytes) else 0, "cached": cached,
                 "requests": 0 if cached else page.get("requests", 0), "final_url": page.get("final_url", url)}
        # Keep blocked redirect destinations as evidence without visiting them.
        facts["redirects"] = [{"url": _bounded(hop.get("url"), 4096), "status": hop.get("status"),
                               "destination": _bounded(hop.get("destination"), 4096)}
                              for hop in (page.get("redirects") or [])[:4] if isinstance(hop, dict)]
        facts["external_redirect"] = _bounded(page.get("external_redirect"), 4096) or None
        if kind == "document":
            self.main_status = page.get("status")
            self.observed_at = page.get("fetched_at") or self.observed_at
            self.final_url = page.get("final_url") or url
        error = str(page.get("error") or "")
        refusal = page.get("status") in {401, 403, 407, 429, 451} or page.get("challenge") or bool(_REFUSAL.search(error))
        decision = "budget_blocked" if re.search(r"BudgetExceeded|budget|plafond", error, re.I) else "refused"
        if (refusal or page.get("error") or page.get("external_redirect") or page.get("truncated") or page.get("compressed")
                or self.bytes_received > self.max_bytes or not isinstance(body, bytes) or len(body) > MAX_BYTES):
            self._fact(message, decision, error or "Réponse incomplète, refusée, externe ou non exploitable", **facts)
            self.main_refused |= bool(kind == "document" and refusal)
            # A killed collection cannot return the latest private robots/clock
            # state. Do not issue another GET using a possibly older cadence.
            self.exhausted |= decision == "budget_blocked" or self.bytes_received >= self.max_bytes or bool(page.get("deadline_exceeded"))
            return {"abort": True, "decision": decision}
        content_type = (page.get("content_type") or "").lower()
        if kind == "document" and analyze_observation(page)["public_state"]["state"] == "blocked":
            self.main_refused = True
            self._fact(message, "refused", "Challenge anti-robot ; aucun contournement", **facts)
            return {"abort": True, "decision": "refused"}
        if kind == "document" and page.get("status") == 200 and content_type.split(";", 1)[0].strip() not in {"", "text/html", "application/xhtml+xml"}:
            self._fact(message, "refused", "Le document principal n'est pas HTML", **facts)
            return {"abort": True, "decision": "refused"}
        allowed_headers = {"content-type", "content-security-policy", "x-content-type-options",
                           "cross-origin-resource-policy", "access-control-allow-origin",
                           "cross-origin-embedder-policy", "cross-origin-opener-policy", "permissions-policy",
                           "referrer-policy", "origin-agent-cluster", "content-language"}
        headers = {}
        for key, value in (page.get("response_headers") or {}).items():
            if key.lower() not in allowed_headers:
                continue
            value = str(value)
            if len(value) > 16384 or re.search(r"[\r\n\x00]", value):
                self._fact(message, "refused", "En-tête de réponse non interprétable ; politique originale non altérée", **facts)
                return {"abort": True, "decision": "refused"}
            headers[key.lower()] = value
        headers.setdefault("content-type", page.get("content_type") or "application/octet-stream")
        if kind == "document":
            restrictive = "frame-src 'none'; child-src 'none'; worker-src 'none'; object-src 'none'; form-action 'none'"
            headers["content-security-policy"] = (headers["content-security-policy"] + ", " if headers.get("content-security-policy") else "") + restrictive
        redirects = page.get("redirects") or []
        if redirects and not cached:
            # The protected collector has already validated each same-host hop.
            # Replay those hops from memory so browser base URLs stay correct.
            for index, hop in enumerate(redirects):
                if index:
                    self.cache[hop["url"]] = {**page, "redirects": redirects[index:]}
            self.cache[page["final_url"]] = {**page, "redirects": []}
            if kind == "document":
                self.document_urls.update(hop["destination"] for hop in redirects)
        self._fact(message, "fetched", **facts)
        if redirects:
            hop = redirects[0]
            return {"status": hop["status"], "headers": {"location": hop["destination"]}, "body": "", "decision": "fetched"}
        return {"status": page.get("status") or 200, "headers": headers,
                "body": base64.b64encode(body).decode("ascii"), "decision": "fetched"}


def _save_screenshot(result, artifact_dir):
    encoded = result.pop("screenshot_data", None)
    if not encoded:
        return
    body = base64.b64decode(encoded, validate=True)
    if len(body) > MAX_SCREENSHOT or body[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Capture PNG non exploitable")
    digest = hashlib.sha256(body).hexdigest()
    path = None
    if artifact_dir is not None:
        folder = Path(artifact_dir).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / (digest + ".png")
        destination.write_bytes(body)
        path = str(destination)
    result["screenshot"] = {"path": path, "sha256": digest, "size_bytes": len(body),
                            "width": int.from_bytes(body[16:20], "big"), "height": int.from_bytes(body[20:24], "big")}


def render_page(url, *, seconds=60, max_requests=80, max_bytes=12 * 1024 * 1024,
                before_request=None, collector=collect_page, artifact_dir=None,
                python_path=None, executable_path=None):
    """Render one known public URL, fail closed before GET when setup is absent."""
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not math.isfinite(seconds) or not 0 < seconds <= MAX_RENDER_SECONDS:
        raise ValueError("Durée navigateur entre 0 et 60 secondes requise")
    if type(max_requests) is not int or not 1 <= max_requests <= MAX_RENDER_GETS:
        raise ValueError("Budget navigateur entre 1 et 80 GET requis")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RENDER_BYTES:
        raise ValueError("Budget navigateur entre 1 et 12 Mio requis")
    url = normalize_url(url)
    result = _base_result(url, seconds, max_requests, max_bytes)
    if collector is collect_page and before_request is None:
        result["error"] = "Réservation GET persistante requise avant toute collecte navigateur"
        return result
    executable = Path(python_path) if python_path is not None else ROOT / ".venv/bin/python"
    unshare = shutil.which("unshare")
    if not unshare or not executable.exists() or os.getuid() == 0 or not Path("/proc/self/ns/net").exists():
        result.update(error="Environnement local ou namespace non disponible ; aucune collecte effectuée")
        return result
    deadline = time.monotonic() + seconds
    capture_reserve = min(8.0, seconds / 2, max(3.0, seconds * 0.2))
    collection_deadline = deadline - capture_reserve
    result["limits"]["capture_reserve_seconds"] = capture_reserve
    broker = _Broker(url, collection_deadline, max_requests, max_bytes, collector, before_request)
    settings = {"url": url, "seconds": seconds, "executable_path": str(executable_path) if executable_path else None,
                "deadline": deadline, "collection_deadline": collection_deadline,
                "parent_net_namespace": os.readlink("/proc/self/ns/net")}
    environment = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TZ") if key in os.environ}
    environment["PLAYWRIGHT_BROWSERS_PATH"] = str(ROOT / ".cache/playwright")
    command = [unshare, "--user", "--map-current-user", "--net", str(executable), "-m", "wp_public_triage.browser_worker"]
    process = temporary = None
    selector = selectors.DefaultSelector()
    try:
        runtime_tmp = ROOT / ".cache/browser-tmp"
        runtime_tmp.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="render-", dir=runtime_tmp)
        cache_dir = Path(temporary.name) / "cache"
        cache_dir.mkdir()
        for key in ("TMPDIR", "TMP", "TEMP"):
            environment[key] = temporary.name
        environment["XDG_CACHE_HOME"] = str(cache_dir)
        process = subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        os.set_blocking(process.stdout.fileno(), False)
        os.set_blocking(process.stdin.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ)
        outgoing = bytearray((json.dumps(settings) + "\n").encode())
        selector.register(process.stdin, selectors.EVENT_WRITE)
        incoming, final = bytearray(), None
        while final is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            events = selector.select(remaining)
            if not events:
                raise TimeoutError
            for key, mask in events:
                if mask & selectors.EVENT_WRITE:
                    count = os.write(process.stdin.fileno(), outgoing[:65536])
                    del outgoing[:count]
                    if not outgoing:
                        selector.unregister(process.stdin)
                if mask & selectors.EVENT_READ:
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        raise RuntimeError("Le worker navigateur s'est arrêté sans résultat")
                    incoming.extend(chunk)
                    if len(incoming) > MAX_MESSAGE:
                        raise ValueError("Message navigateur trop grand")
                    while b"\n" in incoming:
                        raw, _, tail = incoming.partition(b"\n")
                        incoming = bytearray(tail)
                        message = json.loads(raw)
                        if message.get("type") == "request":
                            response = broker.handle(message)
                            outgoing.extend((json.dumps(response) + "\n").encode())
                            try:
                                selector.register(process.stdin, selectors.EVENT_WRITE)
                            except KeyError:
                                pass
                        elif message.get("type") == "event":
                            broker.event(message)
                        elif message.get("type") == "result":
                            final = message["result"]
                            break
                        else:
                            raise ValueError("Protocole navigateur inattendu")
        result.update({key: value for key, value in final.items() if key in result or key == "screenshot_data"})
        _save_screenshot(result, artifact_dir)
    except TimeoutError:
        result.update(state="partial" if broker.resources else "unavailable", error="Échéance navigateur atteinte")
        broker.reasons.append("deadline")
    except Exception as error:
        result.update(state="error" if broker.resources else "unavailable", error="Échec du navigateur (%s)" % type(error).__name__)
        broker.reasons.append("runtime_error")
    finally:
        selector.close()
        try:
            if process is not None:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)
                process.stdin.close()
                process.stdout.close()
        finally:
            # Worker/driver finally blocks cannot run after SIGKILL. The parent
            # owns this exact directory and removes only its own temporary tree.
            if temporary is not None:
                temporary.cleanup()
    result.update(resources=broker.resources, requested_url=url, final_url=broker.final_url,
                  observed_at=broker.observed_at, requests=broker.requests, bytes_received=broker.bytes_received)
    coverage = result["coverage"]
    coverage["reasons"] = list(dict.fromkeys(coverage.get("reasons", []) + broker.reasons))
    for decision in ("policy_blocked", "budget_blocked", "refused"):
        coverage[decision] = sum(resource["decision"] == decision for resource in broker.resources)
    if broker.main_refused:
        result["state"] = "blocked"
    elif result["state"] == "unavailable" and broker.requests:
        result["state"] = "error"
    if broker.main_status != 200:
        coverage["reasons"].append("main_response_unavailable")
    complete = bool(result["dom"].get("ready_state") == "complete" and result.get("screenshot")
                    and not coverage["reasons"] and not any(coverage[decision] for decision in ("policy_blocked", "budget_blocked", "refused")))
    coverage["complete"] = complete
    if complete and result["state"] not in {"unavailable", "error", "blocked"}:
        result["state"] = "observed"
    elif result["state"] == "observed":
        result["state"] = "partial"
    return result
