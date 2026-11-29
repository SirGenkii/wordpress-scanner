"""Passive fingerprints must never turn blocked content or references into a CMS."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from wp_public_triage.technology import ANALYZER_VERSION, MAX_CHARS, MAX_DEPTH, MAX_NODES, analyze_observation


def page(text="<title>Maison de test</title><h1>Bonjour</h1>", **values):
    return {"requested_url": "https://client.example/", "final_url": "https://client.example/",
            "status": 200, "text": text, "fetched_at": "2026-11-21T10:00:00+00:00",
            "content_type": "text/html; charset=utf-8", "truncated": False, **values}


class TechnologyTests(unittest.TestCase):
    def test_received_http_error_keeps_status_separate_from_cms_evidence(self):
        result = analyze_observation(page('<meta name="generator" content="WordPress 6.7"><h1>Page introuvable</h1>', status=404))
        self.assertEqual(result['public_state']['state'], 'http_error')
        self.assertEqual(result['public_state']['status'], 404)
        self.assertEqual(result['cms']['name'], 'WordPress')
        self.assertEqual(result['cms']['state'], 'detected')

    def test_wordpress_error_template_is_probable_only_with_three_structural_markers(self):
        html = '<title>WordPress &gt; Erreur</title><body id="error-page"><div class="wp-die-message"><p>Erreur critique.</p></div></body>'
        result = analyze_observation(page(html, status=500))
        self.assertEqual(result['public_state']['state'], 'http_error')
        self.assertEqual(result['cms']['state'], 'probable')
        self.assertEqual(result['cms']['name'], 'WordPress')
        self.assertEqual(result['cms']['evidence'][0]['kind'], 'wordpress_error_template')
        self.assertIsNone(result['cms']['version'])
        for incomplete in (html.replace('id="error-page"', ''), html.replace('class="wp-die-message"', ''), html.replace('WordPress &gt; Erreur', 'Erreur du service'), '<pre>' + html + '</pre>', '<title>WordPress &gt; Erreur</title>'):
            with self.subTest(incomplete=incomplete):
                self.assertNotEqual(analyze_observation(page(incomplete, status=500))['cms']['name'], 'WordPress')

    def test_partial_refused_expired_and_challenge_error_bodies_are_not_cms_proof(self):
        html = '<meta name="generator" content="WordPress 6.7">'
        for changes in ({'status': 403}, {'status': 451}, {'status': 500, 'truncated': True}, {'status': 500, 'raw_expired': True}, {'status': 500, 'error': 'TLS failure'}, {'status': 500, 'text': '<title>Just a moment...</title>' + html}):
            value = {**page(html), **changes}
            with self.subTest(changes=changes):
                self.assertEqual(analyze_observation(value)['cms']['state'], 'unknown')
        self.assertEqual(analyze_observation(page('<title>Just a moment...</title>' + html, status=500))['public_state']['state'], 'blocked')

    def test_generator_is_a_dated_declaration_not_a_fetched_version(self):
        value = page('<html><head><meta content="WordPress 6.7.2" name="generator"><title>Maison &amp; Co</title></head></html>')
        original = deepcopy(value)
        with patch("socket.create_connection", side_effect=AssertionError("No network")), patch("builtins.eval", side_effect=AssertionError("No evaluation")):
            result = analyze_observation(value)
        self.assertEqual(value, original)
        self.assertEqual(result["cms"]["state"], "detected")
        self.assertEqual(result["cms"]["name"], "WordPress")
        self.assertEqual(result["cms"]["version"], "6.7.2")
        self.assertEqual(result["cms"]["candidates"], ["WordPress"])
        self.assertEqual(result["cms"]["evidence"][0]["scope"], "declared")
        self.assertIn("@content", result["cms"]["evidence"][0]["locator"])
        self.assertEqual(result["title"], "Maison & Co")
        self.assertEqual(result["source_url"], value["final_url"])
        self.assertEqual(result["observed_at"], value["fetched_at"])
        self.assertEqual(result["analyzer_version"], ANALYZER_VERSION)
        json.dumps(result)

    def test_repeated_local_content_only_is_probable_not_corroborated(self):
        result = analyze_observation(page(''.join(f'<img src="/wp-content/uploads/{i}.jpg">' for i in range(40))))
        self.assertEqual(result["cms"]["state"], "probable")
        self.assertEqual(result["cms"]["name"], "WordPress")
        self.assertIsNone(result["cms"]["version"])
        self.assertEqual(len(result["cms"]["evidence"]), 3)
        self.assertEqual(result["public_state"]["coverage"], "complete")

    def test_two_independent_asset_families_corroborate_and_keep_both_proofs(self):
        assets = ''.join(f'<img src="/wp-content/uploads/{i}.jpg">' for i in range(10))
        assets += '<script src="/wp-includes/js/jquery/jquery.min.js?ver=3.7.1"></script>'
        result = analyze_observation(page(assets))
        self.assertEqual(result["cms"]["state"], "detected")
        self.assertEqual({item["kind"] for item in result["cms"]["evidence"]}, {"wp-content_asset", "wp-includes_asset"})
        self.assertIsNone(result["cms"]["version"])

    def test_litespeed_deferred_local_scripts_keep_exact_declarations_and_dated_evidence(self):
        html = '''<link rel="stylesheet" href="/wp-content/themes/fixture/style.css">
        <script type="LiTeSpEeD/JaVaScRiPt" data-src="/wp-includes/js/jquery/jquery.min.js?ver=3.7.1#deferred"></script>'''
        value = page(html)
        original = deepcopy(value)
        with patch('socket.create_connection', side_effect=AssertionError('No network')), \
                patch('builtins.eval', side_effect=AssertionError('No evaluation')):
            result = analyze_observation(value)
        self.assertEqual(value, original)
        self.assertEqual(result['analyzer_version'], ANALYZER_VERSION)
        self.assertEqual(result['observed_at'], value['fetched_at'])
        self.assertEqual(result['cms']['state'], 'detected')
        self.assertEqual(result['cms']['name'], 'WordPress')
        self.assertIsNone(result['cms']['version'])
        evidence = next(item for item in result['cms']['evidence'] if item['kind'] == 'wp-includes_asset')
        self.assertEqual(evidence['value'], 'https://client.example/wp-includes/js/jquery/jquery.min.js?ver=3.7.1#deferred')
        self.assertTrue(evidence['locator'].endswith('/script@data-src'))
        self.assertEqual(evidence['scope'], 'local')
        self.assertEqual(evidence['declaration'], 'deferred')
        self.assertIsNone(evidence['version'])
        self.assertTrue(any('exécution JavaScript non vérifiés' in item for item in result['limitations']))

    def test_litespeed_content_scripts_remain_one_family_and_do_not_invent_component_versions(self):
        html = '<script type="litespeed/javascript" data-src="/wp-content/plugins/woocommerce/main.js?ver=9.9.9"></script>'
        result = analyze_observation(page(html))
        self.assertEqual(result['cms']['state'], 'probable')
        self.assertIsNone(result['cms']['version'])
        self.assertEqual(result['cms']['evidence'][0]['declaration'], 'deferred')
        plugin = result['technologies'][0]
        self.assertEqual(plugin['name'], 'WooCommerce')
        self.assertEqual(plugin['evidence'][0]['declaration'], 'deferred')
        self.assertEqual(plugin['evidence'][0]['scope'], 'local')
        self.assertIsNone(plugin['evidence'][0]['version'])

    def test_normal_src_precedes_litespeed_data_src_without_duplicate_or_fallback(self):
        content = '<img src="/wp-content/uploads/a.jpg">'
        for src in ('/wp-includes/a.js', '/app.js', 'javascript:alert(1)', 'data:text/javascript,example'):
            with self.subTest(src=src):
                html = content + f'<script type="litespeed/javascript" src="{src}" data-src="/wp-includes/a.js"></script>'
                result = analyze_observation(page(html))
                self.assertFalse(any(item['locator'].endswith('@data-src') for item in result['cms']['evidence']))
                self.assertFalse(any(item.get('declaration') for item in result['cms']['evidence']))
                self.assertEqual(result['cms']['state'], 'detected' if src == '/wp-includes/a.js' else 'probable')
                self.assertEqual(len(result['cms']['evidence']), 2 if src == '/wp-includes/a.js' else 1)

    def test_litespeed_deferred_scripts_respect_quotes_comments_and_inert_markup(self):
        script = '<script type="litespeed/javascript" data-src="/wp-includes/a.js"></script>'
        examples = ['<!-- ' + script + ' -->', script.replace('<', '&lt;').replace('>', '&gt;'),
                    '<script>var example=' + repr(script) + ';</script>']
        examples.extend('<' + tag + '>' + script + '</' + tag + '>'
                        for tag in ('pre', 'code', 'samp', 'textarea', 'template', 'xmp'))
        for html in examples:
            with self.subTest(html=html):
                result = analyze_observation(page(html))
                self.assertEqual(result['cms']['state'], 'not_observed')
                self.assertEqual(result['cms']['evidence'], [])

    def test_litespeed_requires_explicit_script_type_local_host_and_real_family_path(self):
        examples = [
            '<script data-src="/wp-includes/a.js"></script>',
            '<script type="text/javascript" data-src="/wp-includes/a.js"></script>',
            '<script type="application/litespeed" data-src="/wp-includes/a.js"></script>',
            '<img type="litespeed/javascript" data-src="/wp-content/a.jpg">',
            '<source type="litespeed/javascript" srcset="/wp-includes/a.js">',
            '<script type="litespeed/javascript" data-src="https://remote.example/wp-includes/a.js"></script>',
            '<script type="litespeed/javascript" data-src="https://client.example.evil.example/wp-content/a.js"></script>',
            '<script type="litespeed/javascript" data-src="https://www.client.example/wp-includes/a.js"></script>',
            '<script type="litespeed/javascript" data-src="/library.js?example=/wp-includes/a.js"></script>',
            '<script type="litespeed/javascript" data-src="javascript:alert(\'/wp-includes/a.js\')"></script>',
            '<script type="litespeed/javascript" data-src="https://user:pass@client.example/wp-includes/a.js"></script>',
            '<script type="litespeed/javascript" data-src="/assets/wordpress/a.js"></script>',
        ]
        for html in examples:
            with self.subTest(html=html):
                result = analyze_observation(page(html))
                self.assertEqual(result['cms']['state'], 'not_observed')
                self.assertEqual(result['cms']['evidence'], [])

    def test_litespeed_relative_declaration_uses_base_without_reclassifying_remote_resources(self):
        deferred = '<script type="litespeed/javascript" data-src="/wp-includes/a.js"></script>'
        result = analyze_observation(page('<base href="https://remote.example/">' + deferred))
        self.assertEqual(result['cms']['state'], 'not_observed')
        self.assertEqual(result['cms']['evidence'], [])
        result = analyze_observation(page('<base href="https://remote.example/"><base href="https://client.example/">' + deferred))
        self.assertEqual(result['cms']['state'], 'not_observed')
        absolute = deferred.replace('/wp-includes/a.js', 'https://client.example/wp-includes/a.js')
        result = analyze_observation(page('<base href="https://remote.example/">' + absolute))
        self.assertEqual(result['cms']['state'], 'probable')
        self.assertEqual(result['cms']['evidence'][0]['scope'], 'local')

    def test_litespeed_oversized_and_partial_documents_keep_unknown_verdict_and_bounds(self):
        supported = '<img src="/wp-content/a.jpg"><script type="litespeed/javascript" data-src="/wp-includes/a.js"></script>'
        cases = [page(supported, truncated=True), page(supported + '<br>' * (MAX_NODES + 1)),
                 page(supported + '<div>' * (MAX_DEPTH + 1)), page(supported + 'a' * MAX_CHARS),
                 page('<script type="litespeed/javascript" data-src="/wp-includes/' + 'a' * 4097 + '"></script>')]
        for value in cases:
            with self.subTest(size=len(value['text'])):
                result = analyze_observation(value)
                self.assertEqual(result['public_state']['state'], 'partial')
                self.assertEqual(result['cms']['state'], 'unknown')
                self.assertIsNone(result['cms']['name'])
                self.assertLessEqual(len(result['cms']['evidence']), 100)

    def test_litespeed_does_not_read_blog_images_or_inline_cms_configuration(self):
        html = '''<img src="data:image/gif;base64,AA" data-src="/blog/wp-content/uploads/a.jpg">
        <source srcset="/blog/wp-content/uploads/a.webp">
        <script>var wpcf7={"api":{"root":"https://client.example/wp-json/"}};</script>'''
        result = analyze_observation(page(html))
        self.assertEqual(result['cms']['state'], 'not_observed')
        self.assertEqual(result['cms']['evidence'], [])

    def test_local_api_advertisement_handles_plain_permalink_without_fetching(self):
        result = analyze_observation(page('<link rel="https://api.w.org/" href="/?rest_route=/">'))
        self.assertEqual(result["cms"]["state"], "detected")
        self.assertEqual(result["cms"]["name"], "WordPress")
        self.assertEqual(result["cms"]["evidence"][0]["value"], "https://client.example/?rest_route=/")

    def test_remote_api_advertisement_remains_a_hint_for_possible_headless_backend(self):
        result = analyze_observation(page('<link rel="https://api.w.org/" href="https://cms.example/wp-json/">'))
        self.assertEqual(result["cms"]["state"], "unknown")
        self.assertIsNone(result["cms"]["name"])
        self.assertEqual(result["cms"]["candidates"], ["WordPress"])
        self.assertEqual(result["cms"]["evidence"][0]["scope"], "external")

    def test_api_relation_without_href_or_non_web_href_is_not_proof(self):
        for href in ("", ' href=""', ' href="javascript:alert(1)"', ' href="data:text/html,wordpress"'):
            with self.subTest(href=href):
                result = analyze_observation(page('<link rel="https://api.w.org/"' + href + '>'))
                self.assertEqual(result["cms"]["state"], "not_observed")

    def test_remote_wordpress_assets_alone_do_not_classify_the_frontend(self):
        result = analyze_observation(page('<script src="https://cdn.example/wp-includes/jquery.js"></script><img src="https://cdn.example/wp-content/a.jpg">'))
        self.assertEqual(result["cms"]["state"], "unknown")
        self.assertIsNone(result["cms"]["name"])
        self.assertEqual({item["scope"] for item in result["cms"]["evidence"]}, {"external"})

    def test_base_url_on_other_host_prevents_false_local_asset_proof(self):
        result = analyze_observation(page('<base href="https://remote.example/"><script src="/wp-includes/a.js"></script><img src="/wp-content/a.jpg">'))
        self.assertEqual(result["cms"]["state"], "unknown")
        self.assertTrue(all(item["value"].startswith("https://remote.example/") for item in result["cms"]["evidence"]))

    def test_editorial_links_and_plain_claims_never_qualify_cms(self):
        html = '''<h1>Nous réparons WordPress</h1><p>Version WordPress 6.7</p>
        <a href="/wp-content/docs/guide.pdf">Guide</a>
        <a href="https://client.example/wp-includes/">Documentation</a>
        <a href="https://api.w.org/">WordPress API</a>'''
        result = analyze_observation(page(html))
        self.assertEqual(result["cms"]["state"], "not_observed")
        self.assertEqual(result["cms"]["evidence"], [])

    def test_comments_escaped_markup_code_and_templates_are_inert(self):
        html = '''<!-- <meta name="generator" content="WordPress 6.7"> -->
        <pre><meta name="generator" content="WordPress 6.7"><img src="/wp-content/a.jpg"></pre>
        <code><link href="/wp-json/" rel="https://api.w.org/"></code>
        <template><script src="/wp-includes/a.js"></script></template>
        <p>&lt;meta name="generator" content="WordPress"&gt;</p>
        <script>let example = '<meta name="generator" content="WordPress">';</script>'''
        result = analyze_observation(page(html))
        self.assertEqual(result["cms"]["state"], "not_observed")

    def test_asset_query_and_similar_domain_do_not_become_local_paths(self):
        html = '''<img src="https://client.example.evil.example/wp-content/a.jpg">
        <script src="/library.js?example=/wp-includes/jquery.js"></script>
        <link rel="stylesheet" href="javascript:alert('/wp-content/test')">'''
        result = analyze_observation(page(html))
        self.assertEqual(result["cms"]["state"], "unknown")
        self.assertEqual(len(result["cms"]["evidence"]), 1)
        self.assertEqual(result["cms"]["evidence"][0]["scope"], "external")

    def test_plugin_and_theme_paths_do_not_reveal_core_or_component_versions(self):
        html = '''<script src="/wp-content/plugins/woocommerce/assets/js/main.js?ver=9.9.9"></script>
        <link rel="stylesheet" href="/wp-content/themes/Divi/style.css?ver=4.8.1">'''
        result = analyze_observation(page(html))
        self.assertEqual(result["cms"]["state"], "probable")
        self.assertIsNone(result["cms"]["version"])
        self.assertEqual({item["name"] for item in result["technologies"]}, {"WooCommerce", "Divi"})
        self.assertEqual({item["category"] for item in result["technologies"]}, {"wordpress_plugin", "wordpress_theme"})
        self.assertTrue(all(e["version"] is None for item in result["technologies"] for e in item["evidence"]))
        self.assertTrue(any("activité" in item for item in result["limitations"]))

    def test_conflicting_explicit_generators_are_ambiguous(self):
        result = analyze_observation(page('<meta name="generator" content="WordPress 6.7"><meta name="generator" content="Drupal 10 (https://drupal.org)">'))
        self.assertEqual(result["cms"]["state"], "ambiguous")
        self.assertEqual(result["cms"]["candidates"], ["Drupal", "WordPress"])
        self.assertIsNone(result["cms"]["name"])
        self.assertIsNone(result["cms"]["version"])

    def test_conflicting_declared_versions_are_preserved_without_one_invented_version(self):
        result = analyze_observation(page('<meta name="generator" content="WordPress 6.7"><meta name="generator" content="WordPress 6.8">'))
        self.assertEqual(result["cms"]["name"], "WordPress")
        self.assertIsNone(result["cms"]["version"])
        self.assertEqual({item["version"] for item in result["cms"]["evidence"]}, {"6.7", "6.8"})

    def test_other_explicit_cms_generators_are_declarations_only(self):
        for generator, name in (("Drupal 11 (https://drupal.org)", "Drupal"), ("Joomla! - Open Source Content Management", "Joomla"),
                                ("PrestaShop", "PrestaShop"), ("Wix.com Website Builder", "Wix"), ("Shopify", "Shopify")):
            with self.subTest(generator=generator):
                result = analyze_observation(page(f'<meta name="generator" content="{generator}">'))
                self.assertEqual(result["cms"]["state"], "detected")
                self.assertEqual(result["cms"]["name"], name)
                self.assertEqual(result["cms"]["evidence"][0]["scope"], "declared")

    def test_partial_or_unavailable_documents_never_produce_cms_verdict(self):
        marker = '<meta name="generator" content="WordPress 6.7">'
        cases = [({"truncated": True}, "partial"), ({"error": "robots.txt illisible"}, "blocked"),
                 ({"status": 403}, "blocked"), ({"status": 429}, "blocked"),
                 ({"status": 500, "text": ""}, "http_error"), ({"status": 404, "text": ""}, "http_error"),
                 ({"status": 204}, "not_observed"),
                 ({"external_redirect": "https://other.example/"}, "redirected"),
                 ({"compressed": True}, "unsupported"), ({"raw_expired": True}, "not_observed"),
                 ({"content_type": "application/json"}, "unsupported"), ({"content_type": "text/plain"}, "unsupported")]
        for changes, state in cases:
            with self.subTest(changes=changes):
                result = analyze_observation({**page(marker), **changes})
                self.assertEqual(result["public_state"]["state"], state)
                self.assertEqual(result["cms"]["state"], "unknown")
                self.assertIsNone(result["cms"]["name"])

    def test_collection_failure_does_not_claim_a_server_refusal_or_outage(self):
        for error in ("DNS lookup failed", "Échéance réelle de collecte atteinte", "TLS certificate verify failed", "Connection reset"):
            with self.subTest(error=error):
                result = analyze_observation(page(error=error))
                self.assertEqual(result["public_state"]["state"], "collection_error")
                self.assertEqual(result["cms"]["state"], "unknown")
                self.assertEqual(result["public_state"]["reason"], error)

    def test_frontend_framework_signals_do_not_choose_a_backend_cms(self):
        html = '''<meta name="generator" content="Astro v5.9.0">
        <link rel="modulepreload" href="/prefix/_nuxt/main.js?ver=1.2.3">
        <p>WordPress en coulisses</p>'''
        result = analyze_observation(page(html))
        self.assertEqual(result["cms"]["state"], "not_observed")
        self.assertIsNone(result["cms"]["name"])
        self.assertEqual({(item["name"], item["category"]) for item in result["technologies"]},
                         {("Astro", "frontend_framework"), ("Nuxt", "frontend_framework")})
        versions = {item["name"]: item["evidence"][0]["version"] for item in result["technologies"]}
        self.assertEqual(versions, {"Astro": "5.9.0", "Nuxt": None})

    def test_framework_names_in_editorial_links_code_or_script_values_are_not_proof(self):
        html = '''<a href="/_nuxt/main.js">Documentation</a>
        <pre><meta name="generator" content="Astro v5.9.0"></pre>
        <script>var sample="/_nuxt/main.js";</script>
        <script src="https://elsewhere.example/_nuxt/runtime.js"></script>'''
        result = analyze_observation(page(html))
        self.assertEqual(result["technologies"], [])

    def test_missing_raw_or_empty_body_preserves_unknown_state(self):
        for missing in ({"text": None}, {"text": ""}, {"text": "  "}):
            result = analyze_observation(page(**missing))
            self.assertEqual(result["cms"]["state"], "unknown")
            self.assertEqual(result["public_state"]["state"], "not_observed")

    def test_challenge_does_not_classify_generator_in_the_interstitial(self):
        for html in ('<title>Just a moment...</title>',
                     '<p>Checking your browser</p><script>var endpoint="/cdn-cgi/challenge-platform/check";</script>'):
            result = analyze_observation(page(html + '<meta name="generator" content="WordPress 6.7">'))
            self.assertEqual(result["public_state"]["state"], "blocked")
            self.assertEqual(result["cms"]["state"], "unknown")
            self.assertEqual(result["cms"]["evidence"], [])

    def test_unknown_is_not_a_claim_of_static_site_or_non_wordpress(self):
        result = analyze_observation(page('<title>Un site statique ou headless</title><script src="/app.js"></script><p>Réalisé en WordPress headless</p>'))
        self.assertEqual(result["public_state"]["state"], "observable")
        self.assertEqual(result["cms"]["state"], "not_observed")
        self.assertIsNone(result["cms"]["name"])
        self.assertTrue(any("headless" in item for item in result["limitations"]))

    def test_long_large_deep_and_many_node_html_are_bounded_unknown(self):
        cases = ['a' * (MAX_CHARS + 1), '<div>' * (MAX_DEPTH + 1), '<br>' * (MAX_NODES + 1), '<img src="' + 'a' * 4097 + '">']
        for html in cases:
            with self.subTest(size=len(html)):
                result = analyze_observation(page('<meta name="generator" content="WordPress 6.7">' + html))
                self.assertEqual(result["public_state"]["state"], "partial")
                self.assertEqual(result["cms"]["state"], "unknown")
                self.assertIsNone(result["cms"]["name"])

    def test_component_inventory_is_bounded_and_marks_incomplete_analysis(self):
        html = ''.join(f'<script src="/wp-content/plugins/plugin-{i}/script.js"></script>' for i in range(150))
        result = analyze_observation(page(html))
        self.assertLessEqual(sum(len(item["evidence"]) for item in result["technologies"]) + len(result["cms"]["evidence"]), 100)
        self.assertEqual(result["public_state"]["state"], "partial")
        self.assertEqual(result["cms"]["state"], "unknown")

    def test_large_uninterpreted_attributes_and_data_images_do_not_hide_valid_proof(self):
        huge = 'a' * 10000
        html = '<div data-component="' + huge + '"></div><img src="data:image/png;base64,' + huge + '">'
        html += '<meta name="generator" content="WordPress 6.7">'
        result = analyze_observation(page(html))
        self.assertEqual(result["public_state"]["state"], "observable")
        self.assertEqual(result["cms"]["name"], "WordPress")

    def test_plugin_generator_name_or_ordinary_generator_mention_is_not_core_proof(self):
        for generator in ("WordPress SEO by Yoast", "A WordPress hosting service", "My WordPress guide", "WordPress123"):
            with self.subTest(generator=generator):
                result = analyze_observation(page(f'<meta name="generator" content="{generator}">'))
                self.assertEqual(result["cms"]["state"], "not_observed")


if __name__ == "__main__":
    unittest.main()
