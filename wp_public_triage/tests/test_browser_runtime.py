"""Network-free broker regressions and optional real isolated-browser fixtures."""
import base64
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wp_public_triage.browser_runtime import MAX_RENDER_BYTES, ROOT, _Broker, render_page


URL = "https://render-fixture.example/"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aCKsAAAAASUVORK5CYII=")


def response(url, body, content_type="text/html", **extra):
    if isinstance(body, str):
        body = body.encode()
    return {"requested_url": url, "final_url": url, "fetched_at": "2026-11-23T21:00:00+00:00", "profile": "direct",
            "status": 200, "body": body, "text": body.decode(errors="replace"), "content_type": content_type,
            "response_headers": {"content-type": content_type}, "sha256": hashlib.sha256(body).hexdigest(),
            "requests": 1, "bytes_received": len(body), "redirects": [], **extra}


def request(url=URL, resource_type="document", **extra):
    return {"url": url, "method": "GET", "resource_type": resource_type, "is_main_frame": True, **extra}


class FixtureCollector:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def __call__(self, url, **options):
        if url not in self.pages:
            raise AssertionError("Unplanned synthetic GET: " + url)
        self.calls.append({"url": url, **{key: value for key, value in options.items() if key != "before_request"}})
        if options.get("before_request"):
            options["before_request"](url)
        return dict(self.pages[url])


class BrokerTests(unittest.TestCase):
    def broker(self, pages, **limits):
        collector = FixtureCollector(pages)
        return _Broker(URL, time.monotonic() + 30, limits.get("max_requests", 80), limits.get("max_bytes", MAX_RENDER_BYTES), collector, None), collector

    def test_methods_private_targets_frames_and_other_navigations_never_reach_collector(self):
        broker, collector = self.broker({})
        cases = (request(method="POST"), request(method="PUT"), request("http://127.0.0.1/private", "fetch"),
                 request("http://localhost/private", "script"), request("http://169.254.169.254/secret", "image"),
                 request("file:///etc/passwd", "image"), request("https://outside.example/", "document"),
                 request(URL, is_main_frame=False), request("https://outside.example/api", "fetch"))
        for message in cases:
            with self.subTest(message=message):
                self.assertTrue(broker.handle(message)["abort"])
        self.assertEqual(collector.calls, [])
        self.assertTrue(all(fact["decision"] == "policy_blocked" for fact in broker.resources))

    def test_cached_resource_redirect_cannot_authorize_a_document_navigation(self):
        destination = "https://cdn.example/final.css"
        page = response(URL + "style.css", "body{}", "text/css", final_url=destination,
                        redirects=[{"url": URL + "style.css", "status": 302, "destination": destination}])
        broker, collector = self.broker({URL + "style.css": page})
        self.assertEqual(broker.handle(request(URL + "style.css", "stylesheet"))["status"], 302)
        self.assertIn(destination, broker.cache)
        self.assertTrue(broker.handle(request(destination, "document"))["abort"])
        self.assertEqual(len(collector.calls), 1)

    def test_document_redirects_replay_validated_body_without_second_get(self):
        destination = URL + "home/"
        page = response(URL, "<h1>Final</h1>", final_url=destination,
                        redirects=[{"url": URL, "status": 302, "destination": destination}])
        broker, collector = self.broker({URL: page}, max_requests=1)
        first = broker.handle(request())
        final = broker.handle(request(destination))
        self.assertEqual(first["headers"]["location"], destination)
        self.assertEqual(base64.b64decode(final["body"]), page["body"])
        self.assertEqual(len(collector.calls), 1)
        self.assertTrue(broker.resources[-1]["cached"])

    def test_external_document_redirect_keeps_destination_without_visiting_it(self):
        destination = "https://outside.example/landing"
        page = response(URL, "", status=302, external_redirect=destination,
                        redirects=[{"url": URL, "status": 302, "destination": destination}])
        broker, collector = self.broker({URL: page})
        self.assertTrue(broker.handle(request())["abort"])
        self.assertEqual([call["url"] for call in collector.calls], [URL])
        self.assertEqual(broker.resources[0]["external_redirect"], destination)
        self.assertEqual(broker.resources[0]["redirects"][0]["destination"], destination)

    def test_refusal_and_request_budgets_are_not_retried_or_reset(self):
        broker, collector = self.broker({URL: response(URL, "Forbidden", status=403)}, max_requests=2)
        self.assertTrue(broker.handle(request())["abort"])
        self.assertTrue(broker.handle(request())["abort"])
        self.assertEqual(len(collector.calls), 1)
        self.assertTrue(broker.main_refused)
        self.assertEqual(broker.requests, 1)
        limited, collector = self.broker({URL: response(URL, "body", requests=2)}, max_requests=2)
        limited.handle(request())
        self.assertTrue(limited.handle(request(URL + "a.js", "script"))["abort"])
        self.assertEqual(limited.resources[-1]["decision"], "budget_blocked")
        self.assertEqual(len(collector.calls), 1)

    def test_collection_timeout_blocks_further_gets_with_unreturned_cadence(self):
        broker, collector = self.broker({URL: response(URL, "", status=None, error="Échéance globale de collecte atteinte", deadline_exceeded=True)})
        broker.handle(request())
        self.assertTrue(broker.handle(request(URL + "next.js", "script"))["abort"])
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(broker.resources[-1]["decision"], "budget_blocked")

    def test_capture_window_stops_new_gets_but_replays_received_redirects(self):
        destination = URL + "home/"
        page = response(URL, "<h1>Already received</h1>", final_url=destination,
                        redirects=[{"url": URL, "status": 302, "destination": destination}])
        broker, collector = self.broker({URL: page})
        broker.handle(request())
        broker.deadline = time.monotonic() - 1
        self.assertEqual(base64.b64decode(broker.handle(request(destination))["body"]), page["body"])
        self.assertTrue(broker.handle(request(URL + "late.js", "script"))["abort"])
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(broker.requests, 1)
        self.assertIn("collection_deadline", broker.reasons)
        self.assertEqual(broker.resources[-1]["decision"], "budget_blocked")

    def test_binary_payload_budget_and_metadata_stay_bounded(self):
        broker, collector = self.broker({URL: response(URL, "body")}, max_bytes=4)
        broker.handle(request())
        self.assertEqual(collector.calls[0]["max_bytes"], 4)
        self.assertTrue(collector.calls[0]["binary_body"])
        self.assertTrue(broker.handle(request(URL + "a.js", "script"))["abort"])
        self.assertEqual(broker.bytes_received, 4)
        self.assertNotIn("body", broker.resources[0])
        json.dumps(broker.resources)

    def test_broker_keeps_private_robots_rules_only_during_this_inspection(self):
        rules = {"https://render-fixture.example": {"rule": True, "checked_at": time.monotonic(), "reason": "robots.txt absent", "delay": 0}}
        first = response(URL, "body", requests=2, _robots_cache=rules)
        broker, collector = self.broker({URL: first, URL + "a.js": response(URL + "a.js", "script", "text/javascript")}, max_requests=3)
        broker.handle(request())
        broker.handle(request(URL + "a.js", "script"))
        self.assertEqual(collector.calls[0]["robots_cache"], {})
        self.assertEqual(collector.calls[1]["robots_cache"], rules)
        self.assertEqual(collector.calls[1]["max_requests"], 1)
        self.assertEqual(broker.requests, 3)
        self.assertNotIn("_robots_cache", broker.cache[URL])
        json.dumps(broker.resources)
        fresh, _ = self.broker({})
        self.assertEqual(fresh.robots_cache, {})

    def test_unavailable_environment_or_missing_persistent_ledger_never_collects(self):
        collector = FixtureCollector({})
        result = render_page(URL, collector=collector, python_path="/does-not-exist")
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(collector.calls, [])
        self.assertEqual(render_page(URL)["state"], "unavailable")
        for options in ({"seconds": 61}, {"seconds": float("nan")}, {"max_requests": 81}, {"max_bytes": MAX_RENDER_BYTES + 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                render_page(URL, **options)


class WorkerCaptureTests(unittest.TestCase):
    def test_navigation_failure_still_samples_dom_and_png_without_claiming_complete(self):
        from wp_public_triage.browser_worker import _render
        engine, browser, context, page = Mock(), Mock(), Mock(), Mock()
        engine.chromium.launch.return_value = browser
        browser.version = "fixture"
        browser.new_context.return_value = context
        context.new_page.return_value = page
        page.goto.side_effect = TimeoutError("Navigation did not finish")
        page.evaluate.return_value = {"document_url": URL, "title": "Partial page", "visible_text": "Already displayed", "ready_state": "complete", "limits_reached": []}
        page.screenshot.return_value = PNG
        fake = SimpleNamespace(sync_playwright=lambda: SimpleNamespace(start=lambda: engine))
        settings = {"url": URL, "seconds": 15, "parent_net_namespace": "different-fixture-namespace"}
        with patch.dict("sys.modules", {"playwright.sync_api": fake}):
            result = _render(settings)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["dom"]["visible_text"], "Already displayed")
        self.assertIn("navigation_incomplete", result["coverage"]["reasons"])
        self.assertEqual(base64.b64decode(result["screenshot_data"]), PNG)
        self.assertFalse(result["coverage"]["complete"])
        self.assertTrue(engine.chromium.launch.call_args.kwargs["chromium_sandbox"])
        context.close.assert_called_once()


_BROWSER_READY = bool(shutil.which("unshare") and os.getuid() != 0 and (ROOT / ".venv/bin/python").exists()
                      and list((ROOT / ".cache/playwright").glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")))


@unittest.skipUnless(_BROWSER_READY, "Optional project Playwright/Chromium and Linux namespace required")
class IsolatedBrowserTests(unittest.TestCase):
    def test_slow_script_keeps_partial_dom_and_png_inside_the_original_deadline(self):
        pages = {URL: response(URL, '<html><body><h1>Visible before script</h1><script src="/slow.js"></script></body></html>')}
        reservations = []
        calls = []

        def collector(url, **options):
            calls.append(url)
            if options.get("before_request"):
                options["before_request"](url)
            if url == URL:
                return dict(pages[url])
            self.assertEqual(url, URL + "slow.js")
            time.sleep(options["seconds"])
            return response(url, b"", "text/javascript", status=None,
                            error="Échéance globale de collecte atteinte", deadline_exceeded=True)

        started = time.monotonic()
        with tempfile.TemporaryDirectory() as folder, patch("socket.create_connection", side_effect=AssertionError("No direct network")):
            result = render_page(URL, collector=collector, before_request=reservations.append,
                                 artifact_dir=folder, seconds=10)
            self.assertEqual(result["state"], "partial", result)
            self.assertTrue(result["dom"], result)
            self.assertEqual(result["dom"]["headings"][0]["text"], "Visible before script")
            self.assertTrue(Path(result["screenshot"]["path"]).is_file())
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(calls, [URL, URL + "slow.js"])
        self.assertEqual(reservations, calls)
        self.assertLess(time.monotonic() - started, 11)

    def test_real_javascript_and_binary_assets_render_only_from_the_broker(self):
        html = '<html><head><title>Fixture</title><link rel="stylesheet" href="/style.css"></head><body><h1 id="result">Before</h1><img src="/pixel.png" width="20" height="20"><script src="/app.js"></script></body></html>'
        pages = {URL: response(URL, html), URL + "style.css": response(URL + "style.css", "h1{color:navy}", "text/css"),
                 URL + "app.js": response(URL + "app.js", 'document.querySelector("#result").textContent="Rendered from real JS";', "text/javascript"),
                 URL + "pixel.png": response(URL + "pixel.png", PNG, "image/png")}
        collector, reservations = FixtureCollector(pages), []
        with tempfile.TemporaryDirectory() as folder, patch("socket.create_connection", side_effect=AssertionError("No parent direct network")):
            result = render_page(URL, collector=collector, before_request=reservations.append, artifact_dir=folder, seconds=15)
            self.assertEqual(result["state"], "observed", result)
            self.assertTrue(result["coverage"]["complete"])
            self.assertEqual(result["dom"]["headings"][0]["text"], "Rendered from real JS")
            self.assertEqual(result["dom"]["images"][0]["natural_width"], 1)
            self.assertEqual(set(reservations), set(pages))
            self.assertTrue(result["isolation"]["network_namespace"])
            self.assertTrue(result["isolation"]["chromium_sandbox"])
            self.assertTrue(Path(result["screenshot"]["path"]).is_file())
            self.assertEqual(result["screenshot"]["width"], 1280)
        self.assertTrue(all(call["binary_body"] for call in collector.calls))

    def test_post_websocket_private_fetch_worker_and_frame_are_blocked(self):
        html = '''<html><body><h1 id="result">Before</h1><iframe src="https://frame.example/"></iframe>
        <script>
          document.querySelector('#result').textContent='JS still rendered';
          fetch('/write',{method:'POST',body:'x'}).catch(()=>{});
          fetch('http://127.0.0.1/private').catch(()=>{});
          fetch('https://outside.example/api').catch(()=>{});
          new WebSocket('wss://socket.example/');
          navigator.serviceWorker.register('/sw.js').catch(()=>{});
          window.open('https://popup.example/');
          void globalThis.RTCPeerConnection;
        </script></body></html>'''
        collector = FixtureCollector({URL: response(URL, html)})
        result = render_page(URL, collector=collector, seconds=15)
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual(result["dom"]["headings"][0]["text"], "JS still rendered")
        self.assertFalse(result["coverage"]["complete"])
        self.assertGreater(result["coverage"]["policy_blocked"], 0)
        self.assertEqual([call["url"] for call in collector.calls], [URL])
        self.assertTrue(any(fact["resource_type"] == "websocket" for fact in result["resources"]))
        self.assertTrue(any(fact["method"] == "POST" for fact in result["resources"]))
        self.assertTrue(any(fact["resource_type"] == "service_worker" for fact in result["resources"]))

    def test_main_refusal_is_blocked_and_preserves_its_observation_date(self):
        collector = FixtureCollector({URL: response(URL, "Forbidden", status=403)})
        result = render_page(URL, collector=collector, seconds=15)
        self.assertEqual(result["state"], "blocked")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["observed_at"], "2026-11-23T21:00:00+00:00")
        self.assertEqual(len(collector.calls), 1)
        self.assertIsNone(result["screenshot"])
        self.assertIn("main_document_not_rendered", result["coverage"]["reasons"])

    def test_css_background_and_svg_are_explicit_graphical_content(self):
        html = '<html style="background-image:linear-gradient(red,blue)"><body><svg width="40" height="40"><rect width="40" height="40" fill="green"/></svg></body></html>'
        collector = FixtureCollector({URL: response(URL, html)})
        result = render_page(URL, collector=collector, seconds=15)
        self.assertEqual(result["state"], "observed", result)
        self.assertGreater(result["dom"]["background_image_count"], 0)
        self.assertEqual(result["dom"]["svg_count"], 1)
        self.assertEqual(result["dom"]["visible_text"], "")

    def test_javascript_main_navigation_is_observed_and_blocked_without_following(self):
        html = '<html><body><h1>Source publique</h1><script>location.href="https://outside.example/landing"</script></body></html>'
        collector = FixtureCollector({URL: response(URL, html)})
        result = render_page(URL, collector=collector, seconds=15)
        self.assertEqual([call["url"] for call in collector.calls], [URL])
        target = next(fact for fact in result["resources"] if fact["url"] == "https://outside.example/landing")
        self.assertEqual(target["decision"], "policy_blocked")
        self.assertEqual(target["resource_type"], "document")
        self.assertTrue(target["is_main_frame"])
        self.assertIsNone(target["status"])
        self.assertEqual(target["requests"], 0)
        self.assertTrue(target["observed_at"])
        self.assertEqual(target["requested_at"], target["observed_at"])
        self.assertFalse(result["coverage"]["complete"])

    def test_page_infinite_script_is_killed_under_the_global_deadline(self):
        collector = FixtureCollector({URL: response(URL, "<script>while(true){}</script>")})
        sentinels = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=separate)
                     for separate in (False, True)]
        temporary_paths, original_temporary = [], tempfile.TemporaryDirectory
        def local_temporary(*args, **kwargs):
            directory = original_temporary(*args, **kwargs)
            temporary_paths.append(Path(directory.name))
            self.assertEqual(Path(directory.name).parent, ROOT / ".cache/browser-tmp")
            return directory
        real_killpg, calls = os.killpg, []
        def checked_killpg(pgid, sig):
            calls.append(pgid)
            # Refuse an unsafe signal before issuing it, even if a regression
            # occurs. Both fake-server witnesses are ours, never user services.
            self.assertEqual(os.getpgid(pgid), pgid)
            self.assertEqual(os.getsid(pgid), pgid)
            self.assertNotEqual(pgid, os.getpgrp())
            self.assertTrue(all(os.getpgid(process.pid) != pgid for process in sentinels))
            return real_killpg(pgid, sig)
        started = time.monotonic()
        try:
            with patch.object(os, "killpg", checked_killpg), patch("wp_public_triage.browser_runtime.tempfile.TemporaryDirectory", side_effect=local_temporary):
                # The global budget includes Chromium startup and reserves half
                # for capture. Leave three seconds to reach the infinite script;
                # a shorter collection window can expire before its first GET.
                result = render_page(URL, collector=collector, seconds=6)
            self.assertTrue(all(process.poll() is None for process in sentinels))
            self.assertTrue(calls)
            self.assertEqual(len(temporary_paths), 1)
            self.assertTrue(all(not path.exists() for path in temporary_paths))
        finally:
            for process in sentinels:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=3)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(result["state"], "partial")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(len(collector.calls), 1)


class WorkerWatchdogTests(unittest.TestCase):
    """Only the executable worker may signal its own isolated process group."""

    def environment(self, **changes):
        values = {"getpid": Mock(return_value=32123), "getpgrp": Mock(return_value=32123),
                  "getsid": Mock(return_value=32123), "getuid": Mock(return_value=1000),
                  "readlink": Mock(return_value="net:[isolated-fixture]")}
        values.update(changes)
        return patch.multiple("wp_public_triage.browser_worker.os", **values)

    def test_timer_uses_the_earlier_absolute_or_sixty_second_deadline(self):
        from wp_public_triage import browser_worker as worker
        for deadline, expected in ((500, 62), (102, 4), (99, 2)):
            with self.subTest(deadline=deadline), self.environment(), patch.object(worker.time, "monotonic", return_value=100), patch.object(worker.threading, "Timer") as timer:
                result = worker._start_watchdog({"seconds": 60, "deadline": deadline, "parent_net_namespace": "net:[parent-fixture]"})
                self.assertEqual(timer.call_args.args[0], expected)
                self.assertTrue(result.daemon)
                result.start.assert_called_once()

    def test_invalid_limits_inherited_groups_and_shared_namespaces_never_arm(self):
        from wp_public_triage import browser_worker as worker
        settings = {"seconds": 5, "deadline": 105, "parent_net_namespace": "net:[parent-fixture]"}
        cases = [({"seconds": seconds}, {}) for seconds in (None, True, 0, 61, float("nan"), float("inf"))]
        cases += [({"deadline": value}, {}) for value in (True, float("nan"), float("inf"))]
        cases += [({}, {"getpgrp": Mock(return_value=123)}), ({}, {"getsid": Mock(return_value=123)}),
                  ({}, {"getuid": Mock(return_value=0)}),
                  ({"parent_net_namespace": "net:[isolated-fixture]"}, {}),
                  ({"parent_net_namespace": None}, {})]
        for limits, environment in cases:
            with self.subTest(limits=limits, environment=environment), self.environment(**environment), patch.object(worker.threading, "Timer") as timer, patch.object(worker.os, "killpg") as kill:
                with self.assertRaises(ValueError):
                    worker._start_watchdog({**settings, **limits})
                timer.assert_not_called()
                kill.assert_not_called()

    def test_expiration_only_signals_the_same_own_group_and_namespace(self):
        from wp_public_triage import browser_worker as worker
        with self.environment(), patch.object(worker.threading, "Timer") as timer, patch.object(worker.os, "killpg") as kill:
            worker._start_watchdog({"seconds": 1, "parent_net_namespace": "net:[parent-fixture]"})
            expire = timer.call_args.args[1]
            expire()
            kill.assert_called_once_with(32123, signal.SIGKILL)
            kill.reset_mock()
            with patch.object(worker.os, "getpgrp", return_value=123):
                expire()
            with patch.object(worker.os, "getsid", return_value=123):
                expire()
            with patch.object(worker.os, "readlink", return_value="net:[other-fixture]"):
                expire()
            kill.assert_not_called()

    def test_main_cancels_on_normal_completion_render_error_and_closed_output(self):
        from wp_public_triage import browser_worker as worker
        for render_error, output_error in ((None, None), (RuntimeError("fixture"), None), (None, BrokenPipeError("fixture"))):
            with self.subTest(render_error=render_error, output_error=output_error), patch.object(worker, "_read", return_value={}), patch.object(worker, "_start_watchdog") as arm, patch.object(worker, "_render", return_value={"state": "observed"}, side_effect=render_error), patch.object(worker, "_emit", side_effect=output_error):
                if output_error:
                    with self.assertRaises(BrokenPipeError):
                        worker.main()
                else:
                    worker.main()
                arm.return_value.cancel.assert_called_once()

    def test_main_refuses_unsafe_watchdog_environment_before_rendering(self):
        from wp_public_triage import browser_worker as worker
        with patch.object(worker, "_read", return_value={}), patch.object(worker, "_start_watchdog", side_effect=ValueError("unsafe fixture")), patch.object(worker, "_render") as render, patch.object(worker, "_emit") as emit:
            worker.main()
        render.assert_not_called()
        self.assertEqual(emit.call_args.args[0]["result"]["state"], "unavailable")

    def test_direct_render_never_arms_a_watchdog_in_the_callers_group(self):
        from wp_public_triage import browser_worker as worker
        settings = {"seconds": 1, "parent_net_namespace": os.readlink("/proc/self/ns/net")}
        with patch.object(worker, "_start_watchdog", side_effect=AssertionError("Direct rendering must not arm a signal")) as arm:
            result = worker._render(settings)
        arm.assert_not_called()
        self.assertEqual(result["state"], "unavailable")


@unittest.skipUnless(_BROWSER_READY, "Optional project Playwright/Chromium and Linux namespace required")
class IsolatedWorkerWatchdogTests(unittest.TestCase):
    def test_worker_group_stops_infinite_javascript_without_an_active_broker(self):
        # The test supplies one synthetic response, then closes both broker
        # pipes. No transport, DB, renderer supervisor or real target is used.
        sentinels = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"], start_new_session=separate)
                     for separate in (False, True)]
        temporary = tempfile.TemporaryDirectory(prefix="watchdog-fixture-")
        worker = None
        caller_group = os.getpgrp()
        environment = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TZ") if key in os.environ}
        environment["PLAYWRIGHT_BROWSERS_PATH"] = str(ROOT / ".cache/playwright")
        for key in ("TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME"):
            environment[key] = temporary.name
        started = time.monotonic()
        settings = {"url": URL, "seconds": 5, "deadline": started + 5,
                    "parent_net_namespace": os.readlink("/proc/self/ns/net")}
        try:
            worker = subprocess.Popen([shutil.which("unshare"), "--user", "--map-current-user", "--net",
                                       str(ROOT / ".venv/bin/python"), "-m", "wp_public_triage.browser_worker"],
                                      cwd=ROOT, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, start_new_session=True)
            self.assertEqual(os.getpgid(worker.pid), worker.pid)
            self.assertEqual(os.getsid(worker.pid), worker.pid)
            self.assertNotEqual(worker.pid, caller_group)
            worker.stdin.write((json.dumps(settings) + "\n").encode())
            worker.stdin.flush()
            with selectors.DefaultSelector() as selector:
                selector.register(worker.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(5), "No synthetic main-document request received")
                message = json.loads(worker.stdout.readline())
            self.assertEqual(message["type"], "request")
            self.assertEqual(message["url"], URL)
            self.assertEqual(message["resource_type"], "document")
            html = b'<html><body>Fixture<script>setTimeout(() => { while(true){} }, 100)</script></body></html>'
            reply = {"status": 200, "headers": {"content-type": "text/html"}, "body": base64.b64encode(html).decode()}
            worker.stdin.write((json.dumps(reply) + "\n").encode())
            worker.stdin.flush()
            worker.stdin.close()
            worker.stdout.close()
            worker.wait(timeout=8)
            self.assertEqual(worker.returncode, -signal.SIGKILL)
            self.assertLess(time.monotonic() - started, 8)
            self.assertEqual(os.getpgrp(), caller_group)
            self.assertTrue(all(process.poll() is None for process in sentinels))
        finally:
            if worker is not None:
                if worker.poll() is None:
                    # Only this test's verified, freshly created group.
                    self.assertEqual(os.getpgid(worker.pid), worker.pid)
                    self.assertEqual(os.getsid(worker.pid), worker.pid)
                    os.killpg(worker.pid, signal.SIGKILL)
                worker.wait(timeout=3)
                if not worker.stdin.closed:
                    worker.stdin.close()
                if not worker.stdout.closed:
                    worker.stdout.close()
            for process in sentinels:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=3)
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
