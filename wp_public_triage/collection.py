"""Reusable public-page collection with explicit network and time budgets.

Sites are fetched using GET only. ``collect_page`` isolates blocking DNS and socket
operations in a short-lived Linux fork worker so its deadline covers the whole task.
No content returned by a site is executed.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import math
import multiprocessing
import re
import signal
import socket
import ssl
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

AGENT = "WP-Public-Triage"
USER_AGENT = AGENT + "/0.2 (public-page discovery)"
HTML_ACCEPT = "text/html,application/xhtml+xml,text/plain"
CSS_ACCEPT = "text/css,*/*"
SCRIPT_ACCEPT = "*/*"
MAX_BYTES = 1024 * 1024
ROBOTS_CACHE_SECONDS = 60
MAX_ROBOTS_ORIGINS = 80
REQUEST_TIMES = {}


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _transport_diagnostic(exc, url):
    """Preserve the actual exception category; never infer TLS from a timeout."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        category = "tls_certificate_verification"
    elif isinstance(exc, ssl.SSLError):
        category = "tls_protocol"
    elif isinstance(exc, socket.gaierror):
        category = "dns_resolution"
    elif isinstance(exc, TimeoutError):
        category = "timeout"
    elif isinstance(exc, ConnectionRefusedError):
        category = "connection_refused"
    elif isinstance(exc, http.client.HTTPException):
        category = "http_protocol"
    elif isinstance(exc, OSError):
        category = "transport_io"
    else:
        category = "policy_or_validation"
    result = {"category": category, "url": url, "exception_type": type(exc).__name__, "message": str(exc)[:250]}
    if isinstance(exc, ssl.SSLCertVerificationError):
        code = getattr(exc, "verify_code", None)
        if type(code) is int:
            result["tls_verify_code"] = code
        message = getattr(exc, "verify_message", None)
        if isinstance(message, str):
            result["tls_verify_message"] = message[:250]
    return result


def _diagnostic_copy(value):
    """Bound primitive facts carried by the private short-lived robots cache."""
    if not isinstance(value, dict):
        return {}
    strings = {"category", "url", "robots_url", "exception_type", "message", "tls_verify_message", "phase", "observed_at", "reason"}
    result = {key: item[:4096 if key in {"url", "robots_url"} else 250] for key, item in value.items()
              if key in strings and isinstance(item, str)}
    for key in ("status", "tls_verify_code"):
        if type(value.get(key)) is int:
            result[key] = value[key]
    return result


def _accept_header(value):
    if value is None:
        return HTML_ACCEPT
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or any(not 32 <= ord(char) <= 126 for char in value):
        raise ValueError("En-tête Accept ASCII imprimable de 1 à 256 caractères requis")
    return value


def normalize_url(value):
    value = value.strip()
    if not value or re.search(r"[\x00-\x20\x7f]", value):
        raise ValueError("URL vide ou caractères de contrôle/espaces")
    if "://" not in value:
        value = "https://" + value
    p = urlsplit(value)
    if p.scheme not in {"http", "https"} or p.username is not None or p.password is not None:
        raise ValueError("HTTP(S) sans identifiants uniquement")
    host = (p.hostname or "").rstrip(".").lower()
    if not host or "%" in host or "\\" in host:
        raise ValueError("Nom d’hôte invalide")
    try:
        host = str(ipaddress.ip_address(host))
    except ValueError:
        host = host.encode("idna").decode("ascii")
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
            raise ValueError("Nom d’hôte invalide")
    port = p.port if p.port is not None else (443 if p.scheme == "https" else 80)
    if port != (443 if p.scheme == "https" else 80):
        raise ValueError("Ports HTTP/HTTPS standards uniquement")
    if any(key.lower() in {"action", "logout", "add-to-cart", "_wpnonce"} for key in parse_qs(p.query, keep_blank_values=True)):
        raise ValueError("URL avec action potentiellement modificatrice ignorée")
    netloc = "[" + host + "]" if ":" in host else host
    return urlunsplit((p.scheme, netloc, p.path or "/", p.query, ""))


def host_key(url):
    host = urlsplit(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


def origin(url):
    p = urlsplit(url)
    return p.scheme + "://" + p.netloc


def public_endpoint(url):
    p = urlsplit(normalize_url(url))
    port = 443 if p.scheme == "https" else 80
    answers = socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(answer[4][0] for answer in answers))
    if not addresses:
        raise ValueError("Résolution DNS vide")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("Adresse réseau non publique bloquée")
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            raise ValueError("Adresse IPv4 encapsulée bloquée")
        if isinstance(ip, ipaddress.IPv6Address) and any(ip in ipaddress.ip_network(prefix) for prefix in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")):
            raise ValueError("Adresse IPv6 de transition bloquée")
    return addresses[0], port


class PinnedHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.create_connection((self.public_ip, self.port), self.timeout)


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        sock = socket.create_connection((self.public_ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class Fetcher:
    """GET bornés, IP épinglée, robots, aucune destination externe suivie."""
    def __init__(self, timeout=10, delay=1.05, max_requests=18, before_request=None, *, binary_body=False, max_bytes=None, robots_cache=None):
        if type(binary_body) is not bool:
            raise ValueError("binary_body doit être un booléen")
        if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
            raise ValueError("Budget d'octets de corps positif requis")
        if robots_cache is not None and not isinstance(robots_cache, dict):
            raise ValueError("Cache robots local invalide")
        self.timeout, self.delay, self.max_requests = timeout, delay, max_requests
        self.before_request = before_request
        self.binary_body, self.max_bytes, self.bytes_received = binary_body, max_bytes, 0
        self.requests = 0
        self.last_request, self.robots_cache, self.crawl_delays = REQUEST_TIMES, {}, {}
        self.robots_checked_at = {}
        self.robots_diagnostics = {}
        self.robots_cache_reused = {}
        for key, entry in list((robots_cache or {}).items())[-MAX_ROBOTS_ORIGINS:]:
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            rule, checked, delay = entry.get("rule"), entry.get("checked_at"), entry.get("delay", 0)
            if (not (rule is None or rule is True or isinstance(rule, RobotFileParser))
                    or not isinstance(checked, (int, float)) or not math.isfinite(checked)
                    or not 0 <= time.monotonic() - checked <= ROBOTS_CACHE_SECONDS
                    or not isinstance(delay, (int, float)) or not math.isfinite(delay) or not 0 <= delay <= 30):
                continue
            self.robots_cache[key] = (rule, str(entry.get("reason") or "robots.txt en cache local")[:250])
            self.robots_checked_at[key] = checked
            self.robots_diagnostics[key] = _diagnostic_copy(entry.get("diagnostic"))
            last_start = entry.get("last_start", 0)
            if isinstance(last_start, (int, float)) and math.isfinite(last_start) and 0 <= last_start <= time.monotonic():
                host = host_key(key)
                self.last_request[host] = max(self.last_request.get(host, 0), last_start)
            if delay:
                self.crawl_delays[key] = delay

    def robots_snapshot(self):
        """Private in-memory rules; never JSON/DB data or a permanent cache."""
        return {key: {"rule": rule, "reason": reason, "checked_at": self.robots_checked_at.get(key, 0),
                      "diagnostic": _diagnostic_copy(self.robots_diagnostics.get(key)),
                      "delay": self.crawl_delays.get(key, 0), "last_start": self.last_request.get(host_key(key), 0)}
                for key, (rule, reason) in self.robots_cache.items()}

    def _single(self, url, profile, *, accept=None):
        if self.requests >= self.max_requests:
            raise ValueError("Budget de requêtes atteint")
        if self.max_bytes is not None and self.bytes_received >= self.max_bytes:
            raise ValueError("Budget d'octets de corps atteint")
        url = normalize_url(url)
        p = urlsplit(url)
        domain = host_key(url)
        delay = max(self.delay, self.crawl_delays.get(origin(url), 0))
        remaining = delay - (time.monotonic() - self.last_request.get(domain, 0))
        if remaining > 0:
            time.sleep(remaining)
        # Reserve every attempt before DNS too: a failed or stalled lookup consumes
        # its task budget and can never bypass a persistent batch counter.
        if self.before_request is not None:
            self.before_request(url)
        self.requests += 1
        ip, port = public_endpoint(url)
        headers = {"User-Agent": USER_AGENT, "Accept": _accept_header(accept), "Accept-Encoding": "identity"}
        if profile == "mobile":
            headers["User-Agent"] = "Mozilla/5.0 (Linux; Android 13; Mobile) " + USER_AGENT
        elif profile == "referrer":
            headers["Referer"] = "https://www.google.com/"
        connection_type = PinnedHTTPS if p.scheme == "https" else PinnedHTTP
        conn = connection_type(p.hostname, port=port, timeout=self.timeout)
        conn.public_ip = ip
        self.last_request[domain] = time.monotonic()
        try:
            conn.request("GET", p.path + ("?" + p.query if p.query else ""), headers=headers)
            response = conn.getresponse()
            read_limit = MAX_BYTES + 1 if self.max_bytes is None else min(MAX_BYTES + 1, self.max_bytes - self.bytes_received)
            body = response.read(read_limit)
            self.bytes_received += len(body)
            truncated = len(body) > MAX_BYTES or (self.max_bytes is not None and len(body) == read_limit)
            body = body[:MAX_BYTES]
            content_type = response.getheader("Content-Type", "")
            charset = re.search(r"charset\s*=\s*[\"']?([\w-]+)", content_type, re.I)
            encoding = charset.group(1) if charset else "utf-8"
            try:
                text = body.decode(encoding, errors="replace")
            except LookupError:
                text = body.decode("utf-8", errors="replace")
            result = {"status": response.status, "text": text, "content_type": content_type,
                    "location": response.getheader("Location"), "truncated": truncated,
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "compressed": response.getheader("Content-Encoding", "identity").lower() not in {"", "identity"}}
            if self.binary_body:
                result["body"] = body
                # Preserve browser-relevant policy and MIME headers, never
                # cookies, auth, transfer encoding or an obsolete body length.
                allowed = ("Content-Type", "Content-Security-Policy", "X-Content-Type-Options",
                           "Cross-Origin-Resource-Policy", "Access-Control-Allow-Origin",
                           "Cross-Origin-Embedder-Policy", "Cross-Origin-Opener-Policy",
                           "Permissions-Policy", "Referrer-Policy", "Origin-Agent-Cluster", "Content-Language")
                result["response_headers"] = {name.lower(): value for name in allowed
                                               if (value := response.getheader(name)) is not None}
            return result
        finally:
            conn.close()

    def robots_allowed(self, url):
        key = origin(url)
        if key in self.robots_cache and not 0 <= time.monotonic() - self.robots_checked_at.get(key, 0) <= ROBOTS_CACHE_SECONDS:
            self.robots_cache.pop(key, None)
            self.robots_checked_at.pop(key, None)
            self.crawl_delays.pop(key, None)
            self.robots_diagnostics.pop(key, None)
        self.robots_cache_reused[key] = key in self.robots_cache
        if key not in self.robots_cache:
            if len(self.robots_cache) >= MAX_ROBOTS_ORIGINS:
                oldest = next(iter(self.robots_cache))
                self.robots_cache.pop(oldest, None)
                self.robots_checked_at.pop(oldest, None)
                self.crawl_delays.pop(oldest, None)
                self.robots_diagnostics.pop(oldest, None)
                self.robots_cache_reused.pop(oldest, None)
            self.robots_checked_at[key] = time.monotonic()
            result = self.fetch(key + "/robots.txt", respect_robots=False)
            status = result.get("status")
            diagnostic = _diagnostic_copy(result.get("transport_diagnostic"))
            diagnostic.update(phase="robots", robots_url=key + "/robots.txt", observed_at=result.get("fetched_at", utcnow()))
            diagnostic.setdefault("url", result.get("final_url") or key + "/robots.txt")
            if type(status) is int:
                diagnostic["status"] = status
            if "category" not in diagnostic:
                diagnostic["category"] = ("http_refusal" if status in {401, 403, 407, 429, 451}
                                          else "http_error" if isinstance(status, int) and status >= 400
                                          else "robots_uninterpretable")
            self.robots_diagnostics[key] = diagnostic
            if result.get("error") or result.get("external_redirect") or result.get("truncated") or result.get("compressed"):
                self.robots_cache[key] = (None, "robots.txt illisible")
            elif status in {404, 410}:
                self.robots_cache[key] = (True, "robots.txt absent")
            elif status is not None and 200 <= status < 300:
                body = result.get("text", "")
                content_type = result.get("content_type", "").lower().split(";", 1)[0].strip()
                if content_type == "text/html" or re.search(r"<!doctype\s+html|<html\b|<title\b", body, re.I):
                    self.robots_cache[key] = (None, "robots.txt renvoie une page HTML/challenge ; non interprétée")
                    return False, self.robots_cache[key][1]
                # RobotFileParser treats arbitrary JSON or 'ACCESS DENIED' as an
                # empty allow rule. A structured, interpretable response is needed.
                lines = [line.split("#", 1)[0].strip() for line in body.lstrip("\ufeff").splitlines()]
                lines = [line for line in lines if line]
                recognized = {"user-agent", "allow", "disallow", "crawl-delay", "request-rate", "sitemap", "host"}
                directives = [line.split(":", 1)[0].strip().lower() for line in lines]
                malformed = any(":" not in line for line in lines)
                recognized_response = not lines or bool(set(directives) & {"user-agent", "sitemap", "host"})
                empty_agent = any(re.fullmatch(r"user-agent\s*:\s*", line, re.I) for line in lines)
                refusal = any(re.match(r"(?:access\s+denied|forbidden|unauthori[sz]ed|blocked|error\s*:)", line, re.I) for line in lines)
                if (content_type not in {"", "text/plain"} or malformed or empty_agent or refusal
                        or not recognized_response or (lines and not set(directives) & recognized)):
                    self.robots_cache[key] = (None, "robots.txt non interprétable ; collecte bloquée")
                    return False, self.robots_cache[key][1]
                # RobotFileParser only understands integer crawl delays. Round
                # fractional delays upward rather than silently ignoring a limit.
                parser_lines = []
                for line in body.lstrip("\ufeff").splitlines():
                    directive, separator, raw_value = line.split("#", 1)[0].partition(":")
                    if separator and directive.strip().lower() == "crawl-delay":
                        try:
                            declared_wait = float(raw_value.strip())
                        except ValueError:
                            declared_wait = float("nan")
                        if not math.isfinite(declared_wait) or declared_wait < 0:
                            self.robots_cache[key] = (None, "robots.txt délai non interprétable ; collecte bloquée")
                            return False, self.robots_cache[key][1]
                        line = "Crawl-delay: %s" % math.ceil(declared_wait)
                    elif separator and directive.strip().lower() == "request-rate":
                        rate_value = raw_value.strip()
                        if not re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*", rate_value):
                            self.robots_cache[key] = (None, "robots.txt cadence non interprétable ; collecte bloquée")
                            return False, self.robots_cache[key][1]
                    parser_lines.append(line)
                parser = RobotFileParser()
                parser.parse(parser_lines)
                wait = parser.crawl_delay(AGENT) or parser.crawl_delay("*") or 0
                rate = parser.request_rate(AGENT) or parser.request_rate("*")
                if rate and rate.requests:
                    wait = max(wait, rate.seconds / rate.requests)
                if wait > 30:
                    self.robots_cache[key] = (None, "robots.txt demande un délai supérieur à 30 s")
                else:
                    self.crawl_delays[key] = wait
                    self.robots_cache[key] = (parser, "robots.txt lu")
            else:
                self.robots_cache[key] = (None, "robots.txt inaccessible (HTTP %s)" % status)
        rule, reason = self.robots_cache[key]
        if rule is None:
            return False, reason
        if rule is True:
            return True, reason
        allowed = rule.can_fetch(AGENT, url)
        return allowed, "robots.txt autorise cette URL" if allowed else "robots.txt interdit cette URL"

    def fetch(self, url, profile="direct", respect_robots=True, *, accept=None):
        request_accept = _accept_header(accept)
        result = {"requested_url": url, "final_url": url, "profile": profile, "fetched_at": utcnow(), "redirects": [],
                  "request_accept": request_accept}
        current = url
        try:
            current = normalize_url(url)
            initial_host = host_key(current)
            seen = set()
            for _ in range(4):
                if current in seen:
                    raise ValueError("Boucle de redirection")
                seen.add(current)
                if respect_robots:
                    allowed, reason = self.robots_allowed(current)
                    if not allowed:
                        diagnostic = _diagnostic_copy(self.robots_diagnostics.get(origin(current)))
                        if reason == "robots.txt interdit cette URL":
                            diagnostic["category"] = "robots_rule_refusal"
                        elif "demande un délai" in reason:
                            diagnostic["category"] = "robots_policy_limit"
                        diagnostic.setdefault("category", "robots_uninterpretable")
                        diagnostic.update(phase="robots", reason=reason,
                                          cache_reused=self.robots_cache_reused.get(origin(current), False))
                        result["robots_diagnostic"] = diagnostic
                        raise ValueError(reason)
                page = self._single(current, profile, accept=request_accept) if accept is not None else self._single(current, profile)
                result.update(page)
                result["final_url"] = current
                if page["status"] not in {301, 302, 303, 307, 308} or not page.get("location"):
                    return result
                destination = normalize_url(urljoin(current, page["location"]))
                result["redirects"].append({"url": current, "status": page["status"], "destination": destination})
                if host_key(destination) != initial_host:
                    result["external_redirect"] = destination
                    return result
                current = destination
            raise ValueError("Limite de redirections atteinte")
        except (OSError, ValueError, http.client.HTTPException, ssl.SSLError) as exc:
            result["error"] = str(exc)[:250]
            if "robots_diagnostic" not in result:
                result["transport_diagnostic"] = _transport_diagnostic(exc, current)
            return result


def _collection_worker(channel, url, seconds, max_requests, before_request, counter, accept, binary_body, max_bytes, robots_cache, deadline=None):
    """Worker entry point. Hooks must open their own database connection after fork."""
    def reserve_attempt(target):
        if before_request is not None:
            before_request(target)
        counter.value += 1

    def stop_timer():
        if deadline is not None:
            signal.setitimer(signal.ITIMER_REAL, 0)

    if deadline is not None:
        # Kernel termination also interrupts libc DNS calls which may not return
        # to a Python signal handler. The parent retains the shared attempt
        # counter and constructs the dated deadline failure when it drains EOF.
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
    try:
        if deadline is not None:
            signal.setitimer(signal.ITIMER_REAL, max(.001, deadline - time.monotonic()))
        fetcher = Fetcher(timeout=min(10, seconds), max_requests=max_requests,
                          before_request=reserve_attempt, binary_body=binary_body, max_bytes=max_bytes, robots_cache=robots_cache)
        result = fetcher.fetch(url, accept=accept) if accept is not None else fetcher.fetch(url)
        result["requests"] = fetcher.requests
        result["bytes_received"] = fetcher.bytes_received
        result["crawl_delays"] = dict(fetcher.crawl_delays)
        if robots_cache is not None:
            result["_robots_cache"] = fetcher.robots_snapshot()
        # A large pipe result can wait for its reader, but no network operation
        # may outlive the deadline while that reader processes another page.
        stop_timer()
        channel.send((result, dict(fetcher.last_request)))
    except Exception as exc:
        # Hooks may raise a typed budget/DB exception outside Fetcher's known
        # transport errors. No traceback, environment or request headers escapes.
        stop_timer()
        channel.send(({
            "requested_url": url, "final_url": url, "profile": "direct",
            "fetched_at": utcnow(), "redirects": [], "requests": counter.value, "request_accept": _accept_header(accept),
            "error": "Échec du collecteur (%s)" % type(exc).__name__,
        }, {}))
    finally:
        stop_timer()
        channel.close()


def _stop_worker(worker):
    if worker.is_alive():
        worker.terminate()
        worker.join(timeout=0.2)
    if worker.is_alive():
        worker.kill()
        worker.join(timeout=0.2)


def _validate_collection_options(seconds, max_requests, accept, binary_body, max_bytes, robots_cache):
    _accept_header(accept)
    if type(binary_body) is not bool:
        raise ValueError("binary_body doit être un booléen")
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
        raise ValueError("Budget d'octets de corps positif requis")
    if robots_cache is not None and not isinstance(robots_cache, dict):
        raise ValueError("Cache robots local invalide")
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Échéance de collecte strictement positive et finie requise")
    if not isinstance(max_requests, int) or max_requests < 1:
        raise ValueError("Budget de requêtes positif requis")
    if "fork" not in multiprocessing.get_all_start_methods():
        raise RuntimeError("La collecte bornée nécessite Linux/Unix avec fork")


class CollectionHandle:
    """One bounded subprocess, polled by its owning orchestration thread.

    Only network collection runs in the child. Reservation hooks must open fresh
    resources, as for ``collect_page``. Results stay private until the caller
    records them; this handle never uses a parent database connection.
    """
    def __init__(self, url, seconds=60, max_requests=18, before_request=None, *,
                 accept=None, binary_body=False, max_bytes=None, robots_cache=None):
        _validate_collection_options(seconds, max_requests, accept, binary_body, max_bytes, robots_cache)
        self.url, self.accept = url, accept
        self.deadline = time.monotonic() + seconds
        self._result, self._closed, self.pid = None, False, None
        context = multiprocessing.get_context("fork")
        self._counter = context.Value("i", 0, lock=False)
        self._receiving, self._sending = context.Pipe(duplex=False)
        self._worker = context.Process(target=_collection_worker,
            args=(self._sending, url, seconds, max_requests, before_request, self._counter,
                  accept, binary_body, max_bytes, robots_cache, self.deadline), daemon=True)
        try:
            self._worker.start()
            self.pid = self._worker.pid
            self._sending.close()
        except BaseException:
            self._cleanup()
            raise

    @property
    def done(self):
        return self._result is not None

    @property
    def closed(self):
        return self._closed

    def _failure(self, *, cancelled=False):
        expired = not cancelled and time.monotonic() >= self.deadline
        result = {"requested_url": self.url, "final_url": self.url, "profile": "direct",
                  "fetched_at": utcnow(), "redirects": [], "requests": self._counter.value,
                  "request_accept": _accept_header(self.accept),
                  "error": ("Collecte annulée" if cancelled else "Échéance globale de collecte atteinte"
                            if expired else "Collecteur interrompu sans résultat"),
                  "deadline_exceeded": expired}
        if cancelled:
            result["cancelled"] = True
        return result

    def _cleanup(self):
        if self._closed:
            return
        try:
            if self._worker.pid is not None:
                _stop_worker(self._worker)
        finally:
            self._receiving.close()
            self._sending.close()
            self._worker.close()
            self._closed = True

    def poll(self, timeout=0):
        """Return None while pending, or the same finalized page on each call.

        ``timeout`` bounds waiting for IPC and is clamped to the original
        deadline. Draining a completed bounded body and process cleanup can add
        a short local delay. Network deadlines also run inside the subprocess.
        """
        if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Délai d'attente fini et positif ou nul requis")
        if self.done:
            return self._result
        try:
            wait = min(timeout, max(0, self.deadline - time.monotonic()))
            if self._receiving.poll(wait):
                try:
                    self._result, request_times = self._receiving.recv()
                    # Completion order is unrelated to request start order.
                    # Never move an origin's politeness clock backwards.
                    for host, started in request_times.items():
                        REQUEST_TIMES[host] = max(REQUEST_TIMES.get(host, 0), started)
                except (EOFError, OSError):
                    self._result = None
                self._cleanup()
                if self._result is None:
                    self._result = self._failure()
            elif time.monotonic() >= self.deadline or not self._worker.is_alive():
                self._cleanup()
                self._result = self._failure()
            return self._result
        except BaseException:
            self.close()
            raise

    def close(self):
        """Cancel unfinished collection and release all owned process resources."""
        if self._closed:
            return
        self._cleanup()
        if self._result is None:
            self._result = self._failure(cancelled=True)

    cancel = close

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def start_collection(url, seconds=60, max_requests=18, before_request=None, *,
                     accept=None, binary_body=False, max_bytes=None, robots_cache=None):
    """Start one bounded collection without waiting; caller must poll or close."""
    return CollectionHandle(url, seconds, max_requests, before_request, accept=accept,
                            binary_body=binary_body, max_bytes=max_bytes, robots_cache=robots_cache)


def collect_page(url, seconds=60, max_requests=18, before_request=None, *, accept=None, binary_body=False, max_bytes=None, robots_cache=None):
    """Fetch one page with a hard wall-clock deadline, including DNS and robots.

    Linux ``fork`` is deliberate: a caller can supply a local reservation hook,
    including a closure. That hook runs in the child and must open fresh resources
    (not reuse a parent's SQLite connection). Every accepted attempt is reserved
    before DNS. The persistent hook remains the source of truth on interruption.

    The parent drains the result before joining the child, allowing the bounded
    HTML response to exceed the operating system's small pipe buffer safely.
    A killed task returns its attempted request count and an explicit deadline
    failure; completed prior tasks are the responsibility of the batch store.

    ``accept`` selects content negotiation, independently of diagnostic profiles.
    The default HTML Accept remains unchanged. Resource callers can supply
    CSS_ACCEPT or SCRIPT_ACCEPT; robots.txt always uses the default policy.
    ``binary_body`` additionally returns the exact bounded body and a small
    response-header allowlist. ``max_bytes`` bounds body bytes read across robots
    and redirects in this collection; reaching it is conservatively partial.
    ``robots_cache`` shares private parsed rules for at most 60 seconds within
    one inspection. The returned ``_robots_cache`` is internal pipe data only;
    it must not be persisted or interpreted as instructions. Each target URL is
    still checked with can_fetch; new origins, TLS and public DNS remain checked.
    """
    with start_collection(url, seconds, max_requests, before_request, accept=accept,
                          binary_body=binary_body, max_bytes=max_bytes, robots_cache=robots_cache) as handle:
        while True:
            result = handle.poll(timeout=max(0, handle.deadline - time.monotonic()))
            if result is not None:
                return result


