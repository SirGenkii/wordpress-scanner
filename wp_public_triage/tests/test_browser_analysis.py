"""Pure rendered-fact triage: corroboration, coverage and false positives."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from wp_public_triage.browser_analysis import BROWSER_ANALYZER_VERSION, analyze_browser


URL = "https://client.example/"
TEXT = "Bienvenue dans notre entreprise. Découvrez les prestations et contactez notre équipe pour un projet."


def capture():
    return {"renderer_version": "browser-1", "requested_url": URL, "final_url": URL,
            "observed_at": "2026-11-23T22:00:00+00:00", "state": "observed", "error": None,
            "coverage": {"complete": True, "reasons": [], "policy_blocked": 0, "refused": 0, "budget_blocked": 0},
            "dom": {"title": "Entreprise Exemple", "visible_text": TEXT,
                    "headings": [{"tag": "h1", "text": "Bienvenue", "editorial": False, "hidden": False}],
                    "element_count": 40, "visible_element_count": 12, "visible_image_count": 1,
                    "canvas_count": 0, "video_count": 0, "background_image_count": 0, "svg_count": 0,
                    "body_text_length": len(TEXT), "broken_images": [],
                    "viewport_width": 1280, "viewport_height": 720, "document_width": 1280,
                    "document_height": 960, "ready_state": "complete"},
            "resources": [], "page_errors": [], "console_errors": [],
            "screenshot": {"path": "/ignored/by/pure/analysis.png", "sha256": "a" * 64,
                           "size_bytes": 5000, "width": 1280, "height": 720}}


def blank_page():
    value = capture()
    value["dom"].update(visible_text="", body_text_length=0, headings=[], visible_element_count=2,
                        visible_image_count=0, canvas_count=0, video_count=0)
    return value


def broken_image(url=URL + "hero.jpg", **overrides):
    return {"src": url, "width": 640, "height": 360, "natural_width": 0, "complete": True,
            "in_viewport": True, **overrides}


def image_response(url=URL + "hero.jpg", **overrides):
    return {"url": url, "method": "GET", "resource_type": "image", "status": 404,
            "content_type": "text/html", "decision": "fetched", "error": None, **overrides}


def codes(value):
    return [row["code"] for row in value["findings"]]


class BrowserAnalysisTests(unittest.TestCase):
    def test_dated_json_contract_is_pure_and_separate_from_cms_and_html(self):
        value = capture()
        original = deepcopy(value)
        with patch("socket.create_connection", side_effect=AssertionError("No network")), patch("builtins.open", side_effect=AssertionError("No artifact I/O")), patch("builtins.eval", side_effect=AssertionError("No execution")):
            result = analyze_browser(value)
        self.assertEqual(value, original)
        self.assertEqual(result["analyzer_version"], BROWSER_ANALYZER_VERSION)
        self.assertEqual(result["renderer_version"], "browser-1")
        self.assertEqual(result["observed_at"], value["observed_at"])
        self.assertEqual(result["source_url"], URL)
        self.assertEqual(result["triage"]["state"], "no_signal")
        self.assertEqual(result["findings"], [])
        self.assertNotIn("cms", result)
        self.assertNotIn("vulnerabilities", result)
        self.assertNotIn("html", result)
        json.dumps(result, allow_nan=False)

    def test_every_incomplete_capture_preserves_unknown_even_with_correlations(self):
        for state in ("partial", "blocked", "unavailable", "error", "not_rendered"):
            with self.subTest(state=state):
                value = blank_page()
                value["state"] = state
                value["page_errors"] = [{"message": "Application failed", "stack": "at https://client.example/main.js:4:3"}]
                result = analyze_browser(value)
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])
                self.assertEqual(len(result["facts"]["page_errors"]), 1)

    def test_budget_policy_refusal_and_missing_dom_are_not_render_failures(self):
        cases = []
        for decision in ("policy_blocked", "budget_blocked", "refused"):
            value = capture()
            value["resources"] = [image_response(decision=decision)]
            value["dom"]["broken_images"] = [broken_image()]
            cases.append(value)
        value = capture(); value["coverage"].update(complete=False, reasons=["request_budget"]); cases.append(value)
        value = capture(); value["coverage"]["refused"] = 1; cases.append(value)
        value = capture(); value["dom"]["ready_state"] = "loading"; cases.append(value)
        value = capture(); value["dom"].pop("visible_text"); cases.append(value)
        value = capture(); value["observed_at"] = None; cases.append(value)
        for value in cases:
            with self.subTest(value=value["coverage"]):
                result = analyze_browser(value)
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])

    def test_requested_external_main_navigation_is_a_fact_even_when_render_is_partial(self):
        value = capture()
        value.update(state="partial", dom={})
        value["coverage"].update(complete=False, policy_blocked=1, reasons=["external_document_policy"])
        event = {"url": "https://outside.example/landing?from=site", "method": "GET", "resource_type": "document",
                 "is_main_frame": True, "decision": "policy_blocked", "status": None,
                 "requested_at": "2026-11-23T22:00:01+00:00", "observed_at": None, "requests": 0}
        value["resources"] = [event]
        original = deepcopy(value)
        with patch("socket.create_connection", side_effect=AssertionError("Destination must not be visited")):
            result = analyze_browser(value)
        self.assertEqual(value, original)
        self.assertEqual(codes(result), ["external_main_navigation_requested"])
        self.assertEqual(result["triage"]["state"], "needs_review")
        self.assertEqual(result["state"], "partial")
        self.assertFalse(result["facts"]["analysis_complete"])
        finding = result["findings"][0]
        self.assertEqual(finding["confidence"], "weak")
        proof = finding["evidence"][0]
        self.assertEqual(proof["requested_at"], event["requested_at"])
        self.assertEqual(proof["requested_url"], event["url"])
        self.assertIn("avant visite", finding["summary"])
        self.assertNotIn("pirat", finding["summary"].lower())

    def test_other_blocked_requests_aliases_and_undated_events_are_not_navigation_signals(self):
        base = {"url": "https://outside.example/landing", "method": "GET", "resource_type": "document",
                "is_main_frame": True, "decision": "policy_blocked", "requested_at": "2026-11-23T22:00:01+00:00"}
        changes = [{"is_main_frame": False}, {"is_main_frame": None}, {"is_main_frame": 1}, {"method": "POST"},
                   {"url": "https://client.example/local"}, {"url": "https://www.client.example/alias"},
                   {"url": "javascript:alert(1)"}, {"requested_at": None}, {"requested_at": "not-a-date"},
                   {"requested_at": "2026-11-23T22:00:01"}]
        changes.extend({"resource_type": kind} for kind in ("iframe", "popup", "fetch", "script", "image"))
        changes.extend({"decision": decision} for decision in ("fetched", "refused", "budget_blocked"))
        for change in changes:
            with self.subTest(change=change):
                value = capture(); value["state"] = "partial"; value["coverage"]["complete"] = False
                value["resources"] = [{**base, **change}]
                result = analyze_browser(value)
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])

    def test_navigation_to_a_different_subdomain_is_not_fused_with_the_source_host(self):
        value = capture(); value["state"] = "partial"; value["coverage"]["complete"] = False
        value["resources"] = [{"url": "https://shop.client.example/", "method": "GET", "resource_type": "document",
                               "is_main_frame": True, "decision": "policy_blocked", "requested_at": "2026-11-23T22:00:01+00:00"}]
        self.assertEqual(codes(analyze_browser(value)), ["external_main_navigation_requested"])

    def test_actual_main_document_http_error_is_independent_of_partial_render(self):
        for status in (404, 410, 500, 502, 503, 599):
            with self.subTest(status=status):
                value = capture(); value.update(state="partial", dom={})
                value["coverage"].update(complete=False, reasons=["main_response_unavailable"])
                value["limits"] = {"seconds": 60, "max_requests": 80, "max_bytes": 12 * 1024 * 1024}
                value["limitations"] = ["Ressources et images incomplètes"]
                resource = {"url": URL, "method": "GET", "resource_type": "document", "is_main_frame": True,
                            "decision": "fetched", "status": status, "error": None,
                            "observed_at": "2026-11-23T22:00:01+00:00"}
                value["resources"] = [resource]
                result = analyze_browser(value)
                self.assertEqual(codes(result), ["main_document_http_error"])
                self.assertEqual(result["triage"]["state"], "needs_review")
                self.assertEqual(result["state"], "partial")
                self.assertFalse(result["facts"]["analysis_complete"])
                self.assertEqual(result["limits"]["max_requests"], 80)
                self.assertIn("main_response_unavailable", result["facts"]["coverage_reasons"])
                self.assertIn("Ressources et images incomplètes", result["limitations"])
                finding = result["findings"][0]
                self.assertEqual(finding["confidence"], "observed")
                self.assertIn("HTTP " + str(status), finding["summary"])
                self.assertIn("autres pages non établis", finding["summary"])
                self.assertEqual(finding["evidence"][0]["observed_at"], resource["observed_at"])
                self.assertEqual(finding["evidence"][0]["url"], URL)

    def test_main_http_rule_never_uses_robots_subresources_refusals_or_transport_errors(self):
        base = {"url": URL, "method": "GET", "resource_type": "document", "is_main_frame": True,
                "decision": "fetched", "status": 500, "error": None, "observed_at": "2026-11-23T22:00:01+00:00"}
        changes = [{"url": URL + "robots.txt"}, {"url": URL + "robots.txt?x=1"}, {"is_main_frame": False},
                   {"is_main_frame": None}, {"method": "HEAD"}, {"method": "POST"}, {"status": 403}, {"status": 429},
                   {"status": None}, {"error": "TLS handshake failed"}, {"observed_at": None},
                   {"observed_at": "not-a-date"}, {"observed_at": "2026-11-23T22:00:01"}]
        changes.extend({"resource_type": kind} for kind in ("image", "script", "stylesheet", "fetch", "iframe", "popup"))
        changes.extend({"decision": decision} for decision in ("refused", "budget_blocked", "policy_blocked"))
        for change in changes:
            with self.subTest(change=change):
                value = capture(); value["state"] = "partial"; value["coverage"]["complete"] = False
                value["resources"] = [{**base, **change}]
                result = analyze_browser(value)
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])

    def test_newer_main_document_response_supersedes_old_http_error(self):
        value = capture(); value["state"] = "partial"; value["coverage"]["complete"] = False
        base = {"url": URL, "method": "GET", "resource_type": "document", "is_main_frame": True,
                "decision": "fetched", "error": None}
        value["resources"] = [{**base, "status": 200, "observed_at": "2026-11-23T22:00:02+00:00"},
                              {**base, "status": 500, "observed_at": "2026-11-23T22:00:01+00:00"}]
        self.assertEqual(analyze_browser(value)["findings"], [])

    def test_blank_page_requires_a_local_exception_and_complete_graphic_facts(self):
        value = blank_page()
        value["page_errors"] = [{"message": "TypeError: Cannot read properties of undefined", "stack": "TypeError\n at https://client.example/app.js:4:2"}]
        result = analyze_browser(value)
        self.assertEqual(codes(result), ["blank_page_with_local_js_exception"])
        self.assertEqual(result["triage"]["state"], "needs_review")
        self.assertEqual(result["findings"][0]["confidence"], "weak")
        self.assertEqual({item["kind"] for item in result["findings"][0]["evidence"]}, {"dom_geometry", "page_error"})
        for key, number in (("canvas_count", 1), ("video_count", 1), ("visible_image_count", 1),
                            ("background_image_count", 1), ("svg_count", 1), ("visible_element_count", 12)):
            modified = deepcopy(value); modified["dom"][key] = number
            self.assertEqual(analyze_browser(modified)["findings"], [])
        modified = deepcopy(value); modified["dom"].pop("canvas_count")
        self.assertEqual(analyze_browser(modified)["findings"], [])
        modified = deepcopy(value); modified["dom"].pop("background_image_count")
        self.assertEqual(analyze_browser(modified)["findings"], [])

    def test_js_errors_and_console_logging_alone_are_only_facts(self):
        for error in ({"message": "TypeError: unexpected value", "stack": "at https://client.example/app.js:4:2"},
                      {"message": "An unlocated error", "stack": ""},
                      {"message": "Advertising code error", "stack": "at https://tracker.example/ad.js:1:1"}):
            value = capture(); value["page_errors"] = [error]; value["console_errors"] = [error]
            result = analyze_browser(value)
            self.assertEqual(result["triage"]["state"], "no_signal")
            self.assertEqual(result["findings"], [])
            self.assertEqual(len(result["facts"]["page_errors"]), 1)
            self.assertEqual(len(result["facts"]["console_errors"]), 1)

    def test_blank_with_third_party_unlocated_or_console_only_errors_is_unknown(self):
        for errors in ([{"message": "TypeError", "stack": "at https://remote.example/ad.js:4:2\n at https://client.example/main.js:2:1"}],
                       [{"message": "TypeError", "stack": "at https://client.example/js/analytics.js:1:1"}],
                       [{"message": "TypeError", "stack": ""}]):
            value = blank_page(); value["page_errors"] = errors
            result = analyze_browser(value)
            self.assertEqual(result["triage"]["state"], "unknown")
            self.assertEqual(result["findings"], [])
        value = blank_page(); value["console_errors"] = [{"message": "TypeError", "stack": "at https://client.example/app.js:1:1"}]
        self.assertEqual(analyze_browser(value)["findings"], [])

    def test_visible_large_image_requires_actual_corresponding_http_failure(self):
        for status in (404, 410, 500, 503):
            value = capture(); value["dom"]["broken_images"] = [broken_image()]
            value["resources"] = [image_response(status=status)]
            result = analyze_browser(value)
            self.assertEqual(codes(result), ["visible_image_http_error"])
            self.assertIn("HTTP " + str(status), result["findings"][0]["evidence"][0]["value"])
            self.assertEqual(result["findings"][0]["confidence"], "observed")

    def test_image_decoding_lazy_tracking_and_unrelated_requests_are_not_http_breakage(self):
        cases = [
            (broken_image(), image_response(status=200)),
            (broken_image(), image_response(url=URL + "other.jpg")),
            (broken_image(), image_response(status=None, error="Network error")),
            (broken_image(), image_response(resource_type="fetch")),
            (broken_image(), image_response(method="POST")),
            (broken_image(in_viewport=False), image_response()),
            (broken_image(complete=False), image_response()),
            (broken_image(natural_width=640), image_response()),
            (broken_image(width=1, height=1), image_response()),
            (broken_image(url=URL + "tracking/pixel.jpg"), image_response(url=URL + "tracking/pixel.jpg")),
            (broken_image(url="https://ads.example/banner.jpg"), image_response(url="https://ads.example/banner.jpg")),
        ]
        for image, response in cases:
            with self.subTest(image=image, response=response):
                value = capture(); value["dom"]["broken_images"] = [image]; value["resources"] = [response]
                self.assertEqual(analyze_browser(value)["findings"], [])

    def test_latest_successful_resource_response_does_not_reuse_old_http_error(self):
        value = capture(); value["dom"]["broken_images"] = [broken_image()]
        value["resources"] = [image_response(), image_response(status=200)]
        self.assertEqual(analyze_browser(value)["findings"], [])
        value["resources"] = [image_response(status=200, observed_at="2026-11-23T22:00:00+00:00"),
                              image_response(status=404, observed_at="2026-11-23T21:59:59+00:00")]
        self.assertEqual(analyze_browser(value)["findings"], [])

    def test_large_horizontal_overflow_is_weak_and_small_rounding_is_ignored(self):
        value = capture(); value["dom"].update(viewport_width=390, document_width=700)
        result = analyze_browser(value)
        self.assertEqual(codes(result), ["large_horizontal_overflow"])
        self.assertEqual(result["findings"][0]["confidence"], "weak")
        self.assertEqual(result["findings"][0]["severity"], "info")
        for width in (390, 391, 420, 500):
            value["dom"]["document_width"] = width
            self.assertEqual(analyze_browser(value)["findings"], [])

    def test_prominent_declarations_use_heading_context_not_synthesized_html(self):
        messages = (("404 Page not found", "rendered_declared_error_page"),
                    ("Page non trouvée", "rendered_declared_error_page"),
                    ("Cette page n’existe pas", "rendered_declared_error_page"),
                    ("Error establishing a database connection", "rendered_database_error_message"),
                    ("There has been a critical error on this website.", "rendered_critical_error_message"),
                    ("Il y a eu une erreur critique sur ce site.", "rendered_critical_error_message"),
                    ("Site en maintenance", "rendered_maintenance_message"),
                    ("Hacked by Example", "rendered_defacement_claim"))
        for message, code in messages:
            value = capture(); value["dom"].update(title=message, visible_text=message,
                    headings=[{"tag": "h1", "text": message, "editorial": False, "hidden": False}])
            result = analyze_browser(value)
            self.assertEqual(codes(result), [code])
            self.assertEqual(result["findings"][0]["evidence"][0]["value"], message)

    def test_editorial_howto_quoted_global_text_and_hidden_heading_do_not_describe_host(self):
        for message in ("404 Page not found", "Page non trouvée", "Cette page n’existe pas", "Error establishing a database connection", "Hacked by Example"):
            value = capture(); value["dom"].update(title=message, visible_text=message,
                        headings=[{"tag": "h1", "text": message, "editorial": True, "hidden": False}])
            self.assertEqual(analyze_browser(value)["findings"], [])
            value["dom"].update(title="Comment corriger une erreur WordPress", headings=[{"tag": "h1", "text": message, "editorial": False}])
            self.assertEqual(analyze_browser(value)["findings"], [])
            value["dom"].update(title="Entreprise", headings=[{"tag": "h1", "text": message, "editorial": False, "hidden": True}])
            self.assertEqual(analyze_browser(value)["findings"], [])
            value["dom"].update(headings=[], visible_text="Exemple de tutoriel : " + message)
            self.assertEqual(analyze_browser(value)["findings"], [])
            value["dom"].update(headings=[{"tag": "h1", "text": message}], visible_text=message)
            self.assertEqual(analyze_browser(value)["findings"], [])

    def test_long_rendered_footer_soft404_requires_two_explicit_prominent_messages(self):
        value = capture()
        value['dom'].update(title='Page non trouvée - Entreprise de fixture',
                            headings=[{'tag': 'h1', 'text': '404', 'editorial': False, 'hidden': False}],
                            visible_text='Un pied de page avec des informations publiques. ' * 80)
        result = analyze_browser(value)
        self.assertEqual([item['code'] for item in result['findings']], ['rendered_declared_error_page'])
        self.assertEqual([row['kind'] for row in result['findings'][0]['evidence']], ['page_title', 'rendered_heading'])
        for title, heading in (('Entreprise', {'tag': 'h1', 'text': 'Page non trouvée', 'editorial': False}),
                               ('Page non trouvée', {'tag': 'h1', 'text': 'Bienvenue', 'editorial': False}),
                               ('Page non trouvée', {'tag': 'h1', 'text': '404', 'editorial': False, 'hidden': True}),
                               ('Page non trouvée', {'tag': 'h1', 'text': '404', 'editorial': True}),
                               ('Comment corriger une page non trouvée', {'tag': 'h1', 'text': '404', 'editorial': False}),
                               ('404 - Produit de fixture', {'tag': 'h1', 'text': '404', 'editorial': False}),
                               ('404', {'tag': 'h1', 'text': '404', 'editorial': False}),
                               ('500 Internal Server Error', {'tag': 'h1', 'text': '500 Internal Server Error', 'editorial': False})):
            with self.subTest(title=title, heading=heading):
                negative = deepcopy(value)
                negative['dom'].update(title=title, headings=[heading])
                self.assertEqual(analyze_browser(negative)['findings'], [])
        value['coverage']['complete'] = False
        self.assertEqual(analyze_browser(value)['findings'], [])

    def test_bounds_invalid_numbers_and_untrusted_content_stay_inert(self):
        value = capture(); value["dom"]["document_width"] = float("nan")
        value["console_errors"] = [{"message": '<img src=x onerror="eval(1)">' * 100, "stack": "x" * 10000}]
        result = analyze_browser(value)
        self.assertEqual(result["findings"], [])
        self.assertLessEqual(len(result["facts"]["console_errors"][0]["message"]), 1500)
        self.assertLessEqual(len(result["facts"]["console_errors"][0]["stack"]), 4000)
        self.assertIsNone(result["facts"]["document_width"])
        json.dumps(result, allow_nan=False)
        value["dom"]["document_width"] = 10 ** 1000
        self.assertIsNone(analyze_browser(value)["facts"]["document_width"])
        value["resources"] = [image_response()] * 200
        result = analyze_browser(value)
        self.assertEqual(result["triage"]["state"], "unknown")
        self.assertLessEqual(result["facts"]["resource_count"], 160)
        with self.assertRaises(ValueError):
            analyze_browser(None)


if __name__ == "__main__":
    unittest.main()
