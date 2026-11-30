"""Passive raw PHP evidence is narrow and never contains source secrets."""
from copy import deepcopy
import json
import unittest

from wp_public_triage.front_analysis import FRONT_ANALYZER_VERSION, analyze_front


BODY = """<?php
$db_password = 'NeverExportThisCredential';
define('WP_USE_THEMES', true);
require __DIR__ . '/wp-blog-header.php';
"""


def response(**changes):
    return {"requested_url": "https://wp.example/index.php", "final_url": "https://wp.example/index.php",
            "profile": "direct", "status": 200, "text": BODY, "content_type": "text/plain; charset=utf-8",
            "fetched_at": "2026-11-30T10:00:00+00:00", **changes}


class PHPSourceExposureTests(unittest.TestCase):
    def test_complete_plain_script_response_has_generic_evidence_without_source_or_credentials(self):
        page = response()
        before = deepcopy(page)
        result = analyze_front(page)
        self.assertEqual(result["analyzer_version"], FRONT_ANALYZER_VERSION)
        self.assertEqual(result["triage"]["state"], "needs_review")
        self.assertEqual([f["code"] for f in result["findings"]], ["php_source_exposed"])
        self.assertEqual(result["findings"][0]["confidence"], "weak")
        self.assertEqual(result["public_state"]["state"], "observable_source")
        self.assertNotIn("NeverExportThisCredential", json.dumps(result))
        self.assertNotIn("db_password", json.dumps(result))
        self.assertEqual(page, before)

    def test_typical_wordpress_front_controller_needs_two_independent_syntax_structures(self):
        body = "<?php\ndefine('WP_USE_THEMES', true);\nrequire __DIR__ . '/wp-blog-header.php';"
        self.assertEqual(analyze_front(response(text=body))["findings"][0]["code"], "php_source_exposed")
        for text in ("<?php hello", "<?php $one = 1; $two = 2;", "<?php /* define('X',true); require 'example.php'; */ hello;"):
            with self.subTest(text=text):
                self.assertFalse(analyze_front(response(text=text))["findings"])

    def test_html_quotes_tutorials_downloads_and_source_views_are_not_exposure_diagnoses(self):
        variants = [response(content_type="text/html", text="<h1>Exemple de code PHP</h1><pre>&lt;?php $one=1; define('X',true);</pre>"),
                    response(final_url="https://wp.example/documentation/example.php"),
                    response(final_url="https://wp.example/snippets/sample.php"),
                    response(final_url="https://wp.example/download.php"),
                    response(final_url="https://wp.example/index.php?source=1"),
                    response(final_url="https://wp.example/index.php?download"),
                    response(content_disposition='attachment; filename="index.php"'),
                    response(final_url="https://wp.example/index.php.txt"),
                    response(content_type="application/octet-stream")]
        for page in variants:
            with self.subTest(page=page):
                self.assertNotIn("php_source_exposed", [f["code"] for f in analyze_front(page)["findings"]])

    def test_refusals_partial_compressed_expired_redirected_or_non200_are_not_source_evidence(self):
        for changes in ({"status": 403}, {"status": 500}, {"status": 404}, {"truncated": True}, {"raw_expired": True},
                        {"compressed": True}, {"external_redirect": "https://elsewhere.example/"}, {"error": "Deadline"},
                        {"challenge": True}, {"status": None}):
            with self.subTest(changes=changes):
                result = analyze_front(response(**changes))
                self.assertNotIn("php_source_exposed", [f["code"] for f in result["findings"]])


if __name__ == "__main__":
    unittest.main()
