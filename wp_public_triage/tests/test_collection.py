"""Network-free regressions for the common collector's real risk boundaries."""
import multiprocessing
import json
import socket
import ssl
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collection


def robots(body, content_type="text/plain", **extra):
    return dict(status=200, text=body, content_type=content_type, location=None,
                truncated=False, compressed=False, **extra)


class RobotsValidationTests(unittest.TestCase):
    def allowed(self, body, content_type="text/plain", **extra):
        fetcher = collection.Fetcher(delay=0)
        with patch.object(fetcher, "_single", return_value=robots(body, content_type, **extra)):
            return fetcher.robots_allowed("https://agency.example/work")

    def test_json_and_arbitrary_text_do_not_become_empty_allow_rules(self):
        for content_type, body in [
            ("application/json", '{"error":"blocked"}'),
            ("text/plain", "ACCESS DENIED"),
            ("text/plain", '{"error":"blocked"}'),
            ("text/plain", "Error: blocked"),
            ("text/plain", "User-agent: *\nAccess denied"),
            ("text/plain", "User-agent: *\nError: blocked"),
            ("text/plain", "User-agent:\nDisallow:"),
        ]:
            with self.subTest(content_type=content_type, body=body):
                allowed, reason = self.allowed(body, content_type)
                self.assertFalse(allowed)
                self.assertIn("non interprétable", reason)

    def test_empty_and_comment_only_robots_remain_interpretable(self):
        for body in ("", " \n", "# No restrictions\n"):
            with self.subTest(body=body):
                self.assertTrue(self.allowed(body)[0])

    def test_supported_rule_reports_correct_allow_reason(self):
        allowed, reason = self.allowed("User-agent: *\nDisallow: /private\n")
        self.assertTrue(allowed)
        self.assertIn("autorise", reason)

    def test_disallow_and_oversized_wait_are_refusals(self):
        self.assertFalse(self.allowed("User-agent: *\nDisallow: /\n")[0])
        allowed, reason = self.allowed("User-agent: *\nCrawl-delay: 31\nDisallow:\n")
        self.assertFalse(allowed)
        self.assertIn("supérieur", reason)

    def test_partial_robots_never_allow_get(self):
        for flag in ("truncated", "compressed"):
            fetcher = collection.Fetcher(delay=0)
            response = robots("User-agent: *\nDisallow:")
            response[flag] = True
            with self.subTest(flag=flag), patch.object(fetcher, "_single", return_value=response) as single:
                result = fetcher.fetch("https://agency.example/work")
                self.assertIn("illisible", result["error"])
                self.assertEqual(single.call_count, 1)

    def test_fractional_delay_is_honored_and_invalid_rates_fail_closed(self):
        fetcher = collection.Fetcher(delay=0)
        with patch.object(fetcher, "_single", return_value=robots("User-agent: *\nCrawl-delay: 2.5\nDisallow:")):
            self.assertTrue(fetcher.robots_allowed("https://agency.example/work")[0])
        self.assertEqual(fetcher.crawl_delays["https://agency.example"], 3)
        for directive in ("Crawl-delay: nonsense", "Crawl-delay: -1", "Request-rate: 0/1", "Request-rate: 1/0"):
            with self.subTest(directive=directive):
                self.assertFalse(self.allowed("User-agent: *\n" + directive)[0])


class RequestAccountingTests(unittest.TestCase):
    def test_hook_and_counter_run_before_failed_dns(self):
        events = []
        def reserve(url):
            events.append("reserved")
        def resolve(url):
            events.append("dns")
            raise OSError("DNS failed")
        fetcher = collection.Fetcher(delay=0, before_request=reserve)
        with patch.object(collection, "public_endpoint", side_effect=resolve):
            result = fetcher.fetch("https://agency.example/", respect_robots=False)
        self.assertEqual(events, ["reserved", "dns"])
        self.assertEqual(fetcher.requests, 1)
        self.assertIn("DNS failed", result["error"])

    def test_rejected_reservation_does_not_perform_dns(self):
        reserve = Mock(side_effect=ValueError("Budget du lot atteint"))
        fetcher = collection.Fetcher(delay=0, before_request=reserve)
        with patch.object(collection, "public_endpoint") as resolve:
            result = fetcher.fetch("https://agency.example/", respect_robots=False)
        resolve.assert_not_called()
        self.assertEqual(fetcher.requests, 0)
        self.assertIn("Budget du lot", result["error"])

    def test_reservation_failure_during_robots_stops_page(self):
        reserve = Mock(side_effect=ValueError("Budget du lot atteint"))
        fetcher = collection.Fetcher(delay=0, before_request=reserve)
        with patch.object(collection, "public_endpoint") as resolve:
            result = fetcher.fetch("https://agency.example/work")
        self.assertEqual(reserve.call_count, 1)
        resolve.assert_not_called()
        self.assertIn("robots.txt illisible", result["error"])

    def test_local_attempt_budget_counts_failed_dns_too(self):
        reserve = Mock()
        fetcher = collection.Fetcher(delay=0, max_requests=1, before_request=reserve)
        with patch.object(collection, "public_endpoint", side_effect=OSError("DNS failed")):
            fetcher.fetch("https://agency.example/", respect_robots=False)
            result = fetcher.fetch("https://agency.example/", respect_robots=False)
        self.assertEqual(reserve.call_count, 1)
        self.assertIn("Budget de requêtes", result["error"])

    def test_blank_state_changing_query_is_rejected(self):
        for query in ("action", "logout=", "add-to-cart=", "_wpnonce="):
            with self.subTest(query=query), self.assertRaises(ValueError):
                collection.normalize_url("https://agency.example/?" + query)
        with self.assertRaises(ValueError):
            collection.normalize_url("https://agency.example:0/")


class FailureDiagnosticTests(unittest.TestCase):
    def certificate_error(self, code=10, message="certificate has expired"):
        error = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] " + message)
        error.verify_code = code
        error.verify_message = message
        return error

    def test_robots_certificate_failure_keeps_exact_typed_facts_and_never_fetches_page(self):
        fetcher = collection.Fetcher(delay=0)
        with patch.object(fetcher, "_single", side_effect=self.certificate_error()) as single:
            result = fetcher.fetch("https://agency.example/contact/")
        self.assertEqual(single.call_count, 1)
        self.assertEqual(single.call_args.args[0], "https://agency.example/robots.txt")
        self.assertEqual(result["error"], "robots.txt illisible")
        self.assertIsNone(result.get("status"))
        self.assertNotIn("transport_diagnostic", result)
        diagnostic = result["robots_diagnostic"]
        self.assertEqual(diagnostic["category"], "tls_certificate_verification")
        self.assertEqual(diagnostic["tls_verify_code"], 10)
        self.assertEqual(diagnostic["tls_verify_message"], "certificate has expired")
        self.assertEqual(diagnostic["url"], "https://agency.example/robots.txt")
        self.assertEqual(diagnostic["phase"], "robots")
        self.assertFalse(diagnostic["cache_reused"])
        self.assertTrue(diagnostic["observed_at"])

    def test_hostname_error_timeout_dns_and_protocol_errors_remain_distinct(self):
        cases = [(self.certificate_error(62, "hostname mismatch"), "tls_certificate_verification", 62),
                 (TimeoutError("timed out"), "timeout", None),
                 (socket.gaierror(-2, "Name or service not known"), "dns_resolution", None),
                 (ssl.SSLError(1, "TLS handshake failed"), "tls_protocol", None)]
        for error, category, code in cases:
            with self.subTest(category=category):
                fetcher = collection.Fetcher(delay=0)
                with patch.object(fetcher, "_single", side_effect=error) as single:
                    result = fetcher.fetch("https://agency.example/")
                self.assertEqual(single.call_count, 1)
                diagnostic = result["robots_diagnostic"]
                self.assertEqual(diagnostic["category"], category)
                self.assertEqual(diagnostic.get("tls_verify_code"), code)
                if code is None:
                    self.assertNotIn("tls_verify_message", diagnostic)

    def test_http_and_robots_rule_refusals_are_not_certificate_errors(self):
        for response, category in [(dict(status=403, text="Forbidden", content_type="text/plain"), "http_refusal"),
                                   (robots("User-agent: *\nDisallow: /\n"), "robots_rule_refusal")]:
            with self.subTest(category=category):
                fetcher = collection.Fetcher(delay=0)
                with patch.object(fetcher, "_single", return_value=response) as single:
                    result = fetcher.fetch("https://agency.example/contact/")
                self.assertEqual(single.call_count, 1)
                self.assertEqual(result["robots_diagnostic"]["category"], category)
                self.assertNotIn("tls_verify_code", result["robots_diagnostic"])
                self.assertTrue(result["error"].startswith("robots.txt"))

    def test_robots_failure_cache_preserves_original_fact_and_marks_reuse(self):
        fetcher = collection.Fetcher(delay=0)
        with patch.object(fetcher, "_single", side_effect=self.certificate_error()):
            first = fetcher.fetch("https://agency.example/one/")
        snapshot = fetcher.robots_snapshot()
        cached = collection.Fetcher(delay=0, robots_cache=snapshot)
        with patch.object(cached, "_single", side_effect=AssertionError("No repeated transport")):
            second = cached.fetch("https://agency.example/two/")
        self.assertEqual(first["robots_diagnostic"]["observed_at"], second["robots_diagnostic"]["observed_at"])
        self.assertTrue(second["robots_diagnostic"]["cache_reused"])
        self.assertEqual(second["robots_diagnostic"]["tls_verify_code"], 10)
        self.assertEqual(second["error"], "robots.txt illisible")

    def test_document_failure_has_its_own_url_and_is_not_called_a_robots_failure(self):
        fetcher = collection.Fetcher(delay=0)
        responses = [robots("User-agent: *\nDisallow:\n"), self.certificate_error()]
        with patch.object(fetcher, "_single", side_effect=responses) as single:
            result = fetcher.fetch("https://agency.example/contact/")
        self.assertEqual(single.call_count, 2)
        self.assertNotIn("robots_diagnostic", result)
        self.assertEqual(result["transport_diagnostic"]["url"], "https://agency.example/contact/")
        self.assertEqual(result["transport_diagnostic"]["tls_verify_code"], 10)

    def test_redirect_failure_diagnostic_names_the_failed_destination(self):
        fetcher = collection.Fetcher(delay=0)
        responses = [dict(status=301, location="https://www.agency.example/"), self.certificate_error(62, "hostname mismatch")]
        with patch.object(fetcher, "_single", side_effect=responses):
            result = fetcher.fetch("https://agency.example/", respect_robots=False)
        self.assertEqual(result["transport_diagnostic"]["url"], "https://www.agency.example/")
        self.assertEqual(result["transport_diagnostic"]["tls_verify_code"], 62)

    def test_robots_redirect_diagnostic_keeps_policy_url_and_actual_failed_destination(self):
        fetcher = collection.Fetcher(delay=0)
        responses = [dict(status=301, location="https://www.agency.example/robots.txt"), self.certificate_error(62, "hostname mismatch")]
        with patch.object(fetcher, "_single", side_effect=responses):
            result = fetcher.fetch("https://agency.example/contact/")
        diagnostic = result["robots_diagnostic"]
        self.assertEqual(diagnostic["robots_url"], "https://agency.example/robots.txt")
        self.assertEqual(diagnostic["url"], "https://www.agency.example/robots.txt")
        self.assertEqual(diagnostic["tls_verify_code"], 62)

    def test_structured_certificate_diagnostic_roundtrips_worker_as_plain_json(self):
        with patch.object(collection.Fetcher, "_single", side_effect=self.certificate_error()):
            result = collection.collect_page("https://agency.example/contact/", seconds=1)
        self.assertEqual(result["robots_diagnostic"]["tls_verify_code"], 10)
        self.assertEqual(json.loads(json.dumps(result))["robots_diagnostic"], result["robots_diagnostic"])


class ContentNegotiationTests(unittest.TestCase):
    def setUp(self):
        # Real _single calls with fake sockets still update the per-process
        # politeness clock; do not leak it into deadline/accounting fixtures.
        timing = patch.object(collection, "REQUEST_TIMES", {})
        timing.start()
        self.addCleanup(timing.stop)

    def connection(self, body=b"body", content_type="text/html"):
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        response.read.side_effect = lambda limit: body[:limit]
        response.getheader.side_effect = lambda key, default=None: {"Content-Type": content_type}.get(key, default)
        return connection

    def test_accept_is_selected_without_changing_diagnostic_profiles(self):
        for profile, accept in (("direct", None), ("direct", collection.CSS_ACCEPT),
                                ("direct", collection.SCRIPT_ACCEPT), ("mobile", None), ("referrer", None)):
            with self.subTest(profile=profile, accept=accept):
                connection = self.connection()
                fetcher = collection.Fetcher(delay=0)
                with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", return_value=connection):
                    result = fetcher.fetch("https://agency.example/asset", profile=profile, respect_robots=False, accept=accept)
                headers = connection.request.call_args.kwargs["headers"]
                self.assertEqual(headers["Accept"], collection.HTML_ACCEPT if accept is None else accept)
                self.assertEqual(headers["Accept-Encoding"], "identity")
                self.assertEqual(result["profile"], profile)
                self.assertEqual(result["request_accept"], headers["Accept"])
                self.assertEqual(connection.public_ip, "93.184.216.34")
                if profile == "mobile":
                    self.assertIn("Android", headers["User-Agent"])
                else:
                    self.assertEqual(headers["User-Agent"], collection.USER_AGENT)
                self.assertEqual(headers.get("Referer"), "https://www.google.com/" if profile == "referrer" else None)

    def test_resource_accept_does_not_change_robots_negotiation_or_refusals(self):
        for rule, allowed in ((b"User-agent: *\nDisallow: /\n", False), (b"User-agent: *\nDisallow:\n", True)):
            with self.subTest(allowed=allowed):
                connections = [self.connection(rule, "text/plain"), self.connection(b"body {}", "text/css")]
                fetcher = collection.Fetcher(delay=0)
                with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", side_effect=connections):
                    result = fetcher.fetch("https://agency.example/main.css", accept=collection.CSS_ACCEPT)
                self.assertEqual(connections[0].request.call_args.kwargs["headers"]["Accept"], collection.HTML_ACCEPT)
                if allowed:
                    self.assertEqual(connections[1].request.call_args.kwargs["headers"]["Accept"], collection.CSS_ACCEPT)
                    self.assertEqual(result["status"], 200)
                else:
                    connections[1].request.assert_not_called()
                    self.assertIn("robots.txt interdit", result["error"])

    def test_invalid_accept_is_rejected_before_worker_or_request(self):
        for accept in ("", "x\r\nInjected: 1", "text/css\x00", "é", "x" * 257, 42):
            with self.subTest(accept=accept), patch.object(collection.multiprocessing, "get_context") as worker, self.assertRaises(ValueError):
                collection.collect_page("https://agency.example/main.css", accept=accept)
            worker.assert_not_called()

    def test_binary_body_is_exact_and_headers_exclude_cookies_and_auth(self):
        body = b'\x89PNG\r\n\x1a\n\x00\xff\x80\xfe'
        connection = self.connection(body, "image/png")
        headers = {"Content-Type": "image/png", "Content-Security-Policy": "default-src 'self'",
                   "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp",
                   "Set-Cookie": "private=value", "Authorization": "secret", "Content-Length": "99999"}
        connection.getresponse.return_value.getheader.side_effect = lambda key, default=None: headers.get(key, default)
        fetcher = collection.Fetcher(delay=0, binary_body=True)
        with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", return_value=connection):
            result = fetcher.fetch("https://agency.example/picture.png", respect_robots=False, accept="*/*")
        self.assertEqual(result["body"], body)
        self.assertEqual(result["response_headers"], {"content-type": "image/png", "content-security-policy": "default-src 'self'",
                                                       "cross-origin-opener-policy": "same-origin", "cross-origin-embedder-policy": "require-corp"})
        self.assertEqual(fetcher.bytes_received, len(body))

    def test_total_body_budget_includes_robots_and_marks_exhaustion_partial(self):
        robots_body = b"User-agent: *\nDisallow:\n"
        connections = [self.connection(robots_body, "text/plain"), self.connection(b"x" * 100, "image/png")]
        fetcher = collection.Fetcher(delay=0, binary_body=True, max_bytes=len(robots_body) + 7)
        with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", side_effect=connections):
            result = fetcher.fetch("https://agency.example/picture.png", accept="*/*")
            blocked = fetcher.fetch("https://agency.example/other.png")
        self.assertEqual(fetcher.bytes_received, len(robots_body) + 7)
        self.assertEqual(result["body"], b"x" * 7)
        self.assertTrue(result["truncated"])
        self.assertEqual(connections[1].getresponse.return_value.read.call_args.args, (7,))
        self.assertIn("octets", blocked["error"])

    def test_ephemeral_robots_cache_avoids_one_get_without_skipping_target_checks(self):
        rules = b"User-agent: *\nDisallow: /private\n"
        calls, reservations = [], []
        def connect(*args, **kwargs):
            connection = self.connection(rules if not calls else b"body {}", "text/plain" if not calls else "text/css")
            calls.append(connection)
            return connection
        first = collection.Fetcher(delay=0, before_request=reservations.append)
        with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", side_effect=connect):
            first.fetch("https://agency.example/main.css")
            second = collection.Fetcher(delay=0, before_request=reservations.append, robots_cache=first.robots_snapshot())
            second.fetch("https://agency.example/next.css")
            denied = second.fetch("https://agency.example/private/data")
        self.assertEqual(reservations, ["https://agency.example/robots.txt", "https://agency.example/main.css", "https://agency.example/next.css"])
        self.assertEqual(first.requests, 2)
        self.assertEqual(second.requests, 1)
        self.assertEqual(len(calls), 3)
        self.assertIn("robots.txt interdit", denied["error"])

    def test_robots_cache_preserves_refusals_new_origin_and_ttl(self):
        first = collection.Fetcher(delay=0)
        with patch.object(first, "_single", return_value=robots("User-agent: *\nDisallow: /")):
            first.fetch("https://agency.example/work")
        snapshot = first.robots_snapshot()
        second = collection.Fetcher(delay=0, robots_cache=snapshot)
        with patch.object(second, "_single", side_effect=[robots("User-agent: *\nDisallow:"), robots("other")]) as single:
            self.assertIn("robots.txt interdit", second.fetch("https://agency.example/work")["error"])
            self.assertEqual(single.call_count, 0)
            second.fetch("https://other.example/asset")
            self.assertEqual(single.call_count, 2)
            self.assertEqual(single.call_args_list[0].args[0], "https://other.example/robots.txt")
        later = time.monotonic() + 61
        with patch.object(collection.time, "monotonic", return_value=later):
            expired = collection.Fetcher(delay=0, robots_cache=snapshot)
            with patch.object(expired, "_single", side_effect=[robots("User-agent: *\nDisallow:"), robots("fresh")]) as single:
                expired.fetch("https://agency.example/work")
                self.assertEqual(single.call_count, 2)

    def test_cached_unreadable_robots_still_blocks_and_crawl_delay_survives(self):
        first = collection.Fetcher(delay=0)
        with patch.object(first, "_single", return_value=robots("ACCESS DENIED")):
            first.fetch("https://agency.example/work")
        second = collection.Fetcher(delay=0, robots_cache=first.robots_snapshot())
        with patch.object(second, "_single") as single:
            self.assertIn("non interprétable", second.fetch("https://agency.example/other")["error"])
            single.assert_not_called()
        allowed = collection.Fetcher(delay=0)
        with patch.object(allowed, "_single", return_value=robots("User-agent: *\nDisallow:\nCrawl-delay: 2.5")):
            allowed.robots_allowed("https://agency.example/work")
        cached = collection.Fetcher(delay=0, robots_cache=allowed.robots_snapshot())
        self.assertEqual(cached.crawl_delays["https://agency.example"], 3)
        cached.last_request["agency.example"] = time.monotonic()
        connection = self.connection(b"body {}", "text/css")
        with patch.object(collection.time, "sleep") as sleep, patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", return_value=connection):
            cached.fetch("https://agency.example/work.css")
        self.assertEqual(cached.requests, 1)
        self.assertGreater(sleep.call_args.args[0], 2.8)

    def test_cache_never_resets_request_byte_budgets_and_is_bounded(self):
        checked = time.monotonic()
        snapshot = {f"https://host{i}.example": {"rule": True, "reason": "robots.txt absent", "checked_at": checked, "delay": 0}
                    for i in range(100)}
        fetcher = collection.Fetcher(delay=0, max_requests=1, max_bytes=3, binary_body=True, robots_cache=snapshot)
        self.assertEqual(len(fetcher.robots_snapshot()), collection.MAX_ROBOTS_ORIGINS)
        connection = self.connection(b"large body", "text/css")
        with patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", return_value=connection):
            result = fetcher.fetch("https://host99.example/asset")
            blocked = fetcher.fetch("https://host99.example/next")
        self.assertEqual(fetcher.requests, 1)
        self.assertEqual(fetcher.bytes_received, 3)
        self.assertEqual(result["body"], b"lar")
        self.assertTrue(result["truncated"])
        self.assertIn("Budget", blocked["error"])


@unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Linux fork required")
class GlobalDeadlineTests(unittest.TestCase):
    def test_crawl_delay_and_last_get_survive_resource_forks_without_global_clock(self):
        def prepare(self, url):
            parser = collection.RobotFileParser()
            parser.parse(["User-agent: *", "Disallow:", "Crawl-delay: 3"])
            self.robots_cache["https://agency.example"] = (parser, "robots.txt lu")
            self.robots_checked_at["https://agency.example"] = time.monotonic()
            self.crawl_delays["https://agency.example"] = 3
            self.last_request["agency.example"] = time.monotonic()
            return {"status": 200}
        with patch.object(collection.Fetcher, "fetch", prepare):
            first = collection.collect_page("https://agency.example/first.css", robots_cache={}, seconds=1)
        cache = first["_robots_cache"]
        self.assertGreater(cache["https://agency.example"]["last_start"], 0)
        original_fetch = collection.Fetcher.fetch
        def report_waits(self, url):
            waits = []
            with patch.object(collection.time, "sleep", side_effect=waits.append):
                result = original_fetch(self, url)
            result["fixture_waits"] = waits
            return result
        connection = Mock()
        reply = connection.getresponse.return_value
        reply.status = 200
        reply.read.return_value = b"body {}"
        reply.getheader.side_effect = lambda key, default=None: {"Content-Type": "text/css"}.get(key, default)
        # Clear even the normal parent REQUEST_TIMES update: the ephemeral
        # snapshot alone must preserve resource -> resource politeness.
        with patch.object(collection, "REQUEST_TIMES", {}), patch.object(collection.Fetcher, "fetch", report_waits), patch.object(collection, "public_endpoint", return_value=("93.184.216.34", 443)), patch.object(collection, "PinnedHTTPS", return_value=connection):
            second = collection.collect_page("https://agency.example/second.css", robots_cache=cache, max_requests=1, seconds=1)
        self.assertEqual(second["requests"], 1)
        self.assertGreater(second["fixture_waits"][0], 2.8)
        self.assertEqual(second["_robots_cache"]["https://agency.example"]["delay"], 3)

    def test_private_parsed_cache_roundtrips_through_collection_pipe(self):
        def fake_fetch(self, url):
            parser = collection.RobotFileParser()
            parser.parse(["User-agent: *", "Disallow: /private"])
            self.robots_cache["https://agency.example"] = (parser, "robots.txt lu")
            self.robots_checked_at["https://agency.example"] = time.monotonic()
            return {"status": 200}
        with patch.object(collection.Fetcher, "fetch", fake_fetch):
            result = collection.collect_page("https://agency.example/asset", robots_cache={}, seconds=1)
        rule = result["_robots_cache"]["https://agency.example"]["rule"]
        self.assertTrue(rule.can_fetch(collection.AGENT, "https://agency.example/allowed"))
        self.assertFalse(rule.can_fetch(collection.AGENT, "https://agency.example/private"))
    def test_binary_options_reach_worker_and_body_survives_pipe(self):
        body = b"\x00\xff\x80\xfe"
        def fake_fetch(self, url):
            self.bytes_received = len(body)
            return {"body": body, "binary_enabled": self.binary_body, "byte_budget": self.max_bytes}
        with patch.object(collection.Fetcher, "fetch", fake_fetch):
            result = collection.collect_page("https://agency.example/picture.png", binary_body=True, max_bytes=42, seconds=1)
        self.assertEqual(result["body"], body)
        self.assertTrue(result["binary_enabled"])
        self.assertEqual(result["byte_budget"], 42)
        self.assertEqual(result["bytes_received"], len(body))

    def test_accept_reaches_worker_without_implicit_profile_change(self):
        def fake_fetch(self, url, *, accept=None):
            return {"requested_url": url, "final_url": url, "status": 200, "profile": "direct", "request_accept": accept}
        with patch.object(collection.Fetcher, "fetch", fake_fetch):
            result = collection.collect_page("https://agency.example/main.css", accept=collection.CSS_ACCEPT, seconds=1)
        self.assertEqual(result["request_accept"], collection.CSS_ACCEPT)
        self.assertEqual(result["profile"], "direct")

    def test_blocking_dns_has_hard_deadline_and_retains_attempt_count(self):
        def stalled_dns(*args, **kwargs):
            time.sleep(5)
        before = {child.pid for child in multiprocessing.active_children()}
        start = time.monotonic()
        with patch.object(collection.socket, "getaddrinfo", side_effect=stalled_dns):
            result = collection.collect_page("https://agency.example/work", seconds=0.15)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertTrue(result["deadline_exceeded"])
        self.assertEqual(result["requests"], 1)
        self.assertEqual({child.pid for child in multiprocessing.active_children()}, before)

    def test_blocking_body_read_has_hard_deadline(self):
        def stalled_fetch(self, url):
            self.before_request(url)
            time.sleep(5)
        start = time.monotonic()
        with patch.object(collection.Fetcher, "fetch", stalled_fetch):
            result = collection.collect_page("https://agency.example/work", seconds=0.15)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertTrue(result["deadline_exceeded"])
        self.assertEqual(result["requests"], 1)

    def test_large_result_is_drained_without_pipe_deadlock(self):
        body = "x" * collection.MAX_BYTES
        def fake_fetch(self, url):
            self.requests = 2
            self.crawl_delays["https://agency.example"] = 3
            return {"requested_url": url, "final_url": url, "status": 200,
                    "text": body, "truncated": True}
        with patch.object(collection.Fetcher, "fetch", fake_fetch):
            result = collection.collect_page("https://agency.example/work", seconds=2)
        self.assertEqual(result["text"], body)
        self.assertEqual(result["requests"], 2)
        self.assertEqual(result["crawl_delays"], {"https://agency.example": 3})
        self.assertTrue(result["truncated"])

    def test_invalid_deadline_does_not_start_worker(self):
        for value in (0, -1, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                collection.collect_page("https://agency.example", seconds=value)


if __name__ == "__main__":
    unittest.main()
