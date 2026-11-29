"""Synthetic evidence, refusals and misleading prose for passive front triage."""
from copy import deepcopy
import hashlib
import json
from html import escape
import unittest
from unittest.mock import patch

from wp_public_triage.front_analysis import (
    FRONT_ANALYZER_VERSION, MAX_ANCHORS, MAX_CHARS, MAX_DEPTH, MAX_EVIDENCE,
    MAX_EVIDENCE_CHARS, MAX_FINDINGS, MAX_NODES, MAX_RECORDS, MAX_VISIBLE_CHARS,
    analyze_front, critical_assets,
)


NORMAL_TEXT = "Nous présentons notre activité locale, nos prestations et nos réalisations. Contactez notre équipe pour plus de renseignements."


def page(text=None, **values):
    return {"requested_url": "https://client.example/", "final_url": "https://client.example/",
            "status": 200, "text": text if text is not None else f"<title>Entreprise locale</title><h1>Bienvenue</h1><p>{NORMAL_TEXT}</p>",
            "fetched_at": "2026-11-23T10:00:00+00:00", "content_type": "text/html; charset=utf-8",
            "truncated": False, **values}


def codes(result):
    return [item["code"] for item in result["findings"]]


class FrontAnalysisTests(unittest.TestCase):
    def native_warning(self, line, path='/srv/site/wp-content/themes/fixture/template.php'):
        return '<br><b>Warning</b>: Undefined array key &quot;id&quot; in <b>' + path + '</b> on line <b>' + str(line) + '</b><br>'

    def warning_prefix(self):
        return '<title>Commande de fixture</title><header><div>Accueil Carte Restaurants Commander</div></header><h1>Commander</h1><p>' + NORMAL_TEXT * 3 + '</p>'

    def test_two_distinct_native_php_warnings_after_navigation_are_dated_runtime_evidence(self):
        value = page(self.warning_prefix() + self.native_warning(141) + '<p>En livraison</p>' + self.native_warning(219))
        before = deepcopy(value)
        result = analyze_front(value)
        self.assertEqual(codes(result), ['php_runtime_error'])
        finding = result['findings'][0]
        self.assertEqual(finding['confidence'], 'observed')
        self.assertEqual(len(finding['evidence']), 2)
        self.assertEqual([e['kind'] for e in finding['evidence']], ['visible_php_diagnostic'] * 2)
        self.assertTrue(all(e['locator'].endswith('/b') for e in finding['evidence']))
        self.assertIn('line 141', finding['evidence'][0]['value'])
        self.assertIn('line 219', finding['evidence'][1]['value'])
        self.assertIn('impact fonctionnel non établis', finding['summary'])
        self.assertEqual(result['observed_at'], value['fetched_at'])
        self.assertEqual(result['public_state']['status'], 200)
        self.assertEqual(result['analyzer_version'], FRONT_ANALYZER_VERSION)
        self.assertEqual(value, before)

    def test_secondary_php_exception_requires_native_complete_distinct_unquoted_diagnostics(self):
        one, two, three = self.native_warning(141), self.native_warning(219), self.native_warning(300)
        prefix = self.warning_prefix()
        for html in (
            prefix + one,
            prefix + one + one,
            prefix + one + self.native_warning('0141'),
            prefix + '<p>Warning: Undefined array key id in /srv/site/theme.php on line 141</p>' * 2,
            prefix + '<div class="' + escape(one + two, quote=True) + '">Contenu normal</div>',
            prefix + '<div data-diagnostics="' + escape(one + two, quote=True) + '">Contenu normal</div>',
            prefix + '<article>' + one + two + '</article>',
            prefix + '<blockquote>' + one + two + '</blockquote>',
            prefix + '<pre>' + one + two + '</pre>',
            prefix + '<div hidden>' + one + two + '</div>',
            prefix + '<div style="display:none">' + one + two + '</div>',
            prefix + '<template>' + one + two + '</template>',
            prefix + '<p>Exemples de diagnostics PHP :</p>' + one + two + three,
            prefix + '<p>Nous expliquons ce message :</p>' + one + two + three,
            prefix + '<p>«</p>' + one + two + three + '<p>»</p>',
            prefix + '<p>“</p>' + one + two + three + '<p>”</p>',
            prefix + '<p>"</p>' + one + two + three + '<p>"</p>',
            prefix + self.native_warning(141, 'relative/theme.php') + self.native_warning(219, 'relative/theme.php'),
            prefix + self.native_warning(141, '/srv/site/theme.html') + self.native_warning(219, '/srv/site/theme.html'),
            prefix + one.replace('<b>Warning</b>', '<span>Warning</span>') + two,
            prefix + one.replace('<b>141</b>', '<span>141</span>') + two,
            '<title>Comment corriger les erreurs PHP</title><p>' + NORMAL_TEXT * 3 + '</p>' + one + two,
        ):
            with self.subTest(html=html[:160]):
                self.assertEqual(analyze_front(page(html))['findings'], [])

    def test_broken_attribute_warning_is_not_evidence_for_two_later_visible_diagnostics(self):
        attribute_warning = self.native_warning(54).replace('&quot;id&quot;', '"id"')
        broken = '<div class="' + attribute_warning + ' col-lg-6">Choisir un établissement</div>'
        result = analyze_front(page(self.warning_prefix() + broken + self.native_warning(141) + self.native_warning(219)))
        self.assertEqual(codes(result), ['php_runtime_error'])
        evidence = result['findings'][0]['evidence']
        self.assertEqual(len(evidence), 2)
        self.assertTrue(evidence[0]['value'].endswith('line 141'))
        self.assertTrue(evidence[1]['value'].endswith('line 219'))
        self.assertFalse(any('line 54' in item['value'] for item in evidence))

    def test_secondary_php_warnings_require_complete_bounded_collection(self):
        body = self.warning_prefix() + self.native_warning(141) + self.native_warning(219)
        self.assertEqual(codes(analyze_front(page(body + '<p>' + NORMAL_TEXT * 30 + '</p>'))), ['php_runtime_error'])
        for changes in ({'truncated': True}, {'raw_expired': True}, {'compressed': True},
                        {'status': 403}, {'error': 'robots.txt: accès interdit'}):
            with self.subTest(changes=changes):
                result = analyze_front(page(body, **changes))
                self.assertEqual(result['triage']['state'], 'unknown')
                self.assertEqual(result['findings'], [])
        limited = analyze_front(page(body + '<div>' * (MAX_DEPTH + 1)))
        self.assertEqual(limited['triage']['state'], 'unknown')
        self.assertEqual(limited['findings'], [])

    def test_main_clinical_article_requires_two_distinct_native_php_locations(self):
        path = '/srv/clinic/wp-content/themes/fixture/single.php'
        diagnostics = (self.native_warning(12, path) + self.native_warning(12, path).replace('Undefined array key', 'Attempt to read property')
                       + self.native_warning(13, path) + self.native_warning(13, path).replace('Undefined array key', 'Attempt to read property'))
        for opening, closing in (('<main><article>', '</article></main>'),
                                 ('<section role="main"><article>', '</article></section>'),
                                 ('<article role="MAIN">', '</article>'),
                                 ('<main><article class="type-structures" itemtype="https://schema.org/WebPage">', '</article></main>')):
            original = page('<title>Centre de soins de fixture</title><header>Accueil Services Contact</header>'
                            + opening + '<h1>Centre d’accueil thérapeutique</h1><p>' + NORMAL_TEXT + '</p>'
                            + diagnostics + closing)
            before = deepcopy(original)
            with self.subTest(opening=opening), patch('socket.create_connection', side_effect=AssertionError('No network')):
                result = analyze_front(original)
            self.assertEqual(codes(result), ['php_runtime_error'])
            self.assertEqual(len(result['findings'][0]['evidence']), 2)
            self.assertTrue(result['findings'][0]['evidence'][0]['value'].endswith('line 12'))
            self.assertTrue(result['findings'][0]['evidence'][1]['value'].endswith('line 13'))
            self.assertEqual(result['observed_at'], original['fetched_at'])
            self.assertEqual(result['public_state']['coverage'], 'complete')
            self.assertEqual(original, before)

    def test_main_article_does_not_relax_plain_messages_quotes_or_editorial_guards(self):
        pair = self.native_warning(12) + self.native_warning(13)
        for html in (
            '<article>' + pair + '</article>',
            '<section role="region"><article>' + pair + '</article></section>',
            '<main><article>' + self.native_warning(12) * 2 + '</article></main>',
            '<main><article><p>Warning: Undefined array key id in /srv/site/fixture.php on line 12</p>'
            '<p>Warning: Undefined array key id in /srv/site/fixture.php on line 13</p></article></main>',
            '<main><article>Il y a eu une erreur critique sur ce site.</article></main>',
            '<main><article>Error establishing a database connection</article></main>',
            '<main><article><h1>Comment corriger les erreurs PHP</h1>' + pair + '</article></main>',
            '<main><article><h1>How to fix PHP errors</h1>' + pair + '</article></main>',
            '<title>Company</title><main><article><h1>Troubleshooting WordPress</h1>' + pair + '</article></main>',
            '<main><article><p>Nous expliquons ce message :</p>' + pair + '</article></main>',
            '<p>Exemples de diagnostics PHP :</p><main><article>' + pair + '</article></main>',
            '<main><article><p>«</p>' + pair + '<p>»</p></article></main>',
            '<title>Tutoriel PHP</title><main><article>' + pair + '</article></main>',
            '<blockquote><main><article>' + pair + '</article></main></blockquote>',
        ):
            with self.subTest(html=html[:120]):
                self.assertEqual(analyze_front(page(html))['findings'], [])
        for opening, closing in (('<blockquote>', '</blockquote>'), ('<q>', '</q>'), ('<pre>', '</pre>'),
                                 ('<code>', '</code>'), ('<samp>', '</samp>'), ('<kbd>', '</kbd>'),
                                 ('<nav>', '</nav>'), ('<footer>', '</footer>'),
                                 ('<div class="testimonial">', '</div>'), ('<div class="comment">', '</div>'),
                                 ('<div hidden>', '</div>'), ('<div style="display:none">', '</div>'),
                                 ('<template>', '</template>'), ('<script>', '</script>')):
            with self.subTest(opening=opening):
                self.assertEqual(analyze_front(page('<main><article>' + opening + pair + closing + '</article></main>'))['findings'], [])
        for heading in ('<h1 hidden>Troubleshooting WordPress</h1>',
                        '<blockquote><h1>Troubleshooting WordPress</h1></blockquote>',
                        '<h1><pre>Troubleshooting WordPress</pre></h1>',
                        '<h1><code>Troubleshooting WordPress</code></h1>'):
            with self.subTest(heading=heading):
                result = analyze_front(page('<title>Company</title><main><article>' + heading + pair + '</article></main>'))
                self.assertEqual(codes(result), ['php_runtime_error'])

    def test_main_article_php_stream_keeps_completeness_and_attribute_guards(self):
        pair = self.native_warning(12) + self.native_warning(13)
        body = '<title>Centre de soins</title><main><article><h1>Centre thérapeutique</h1>' + pair + '</article></main>'
        for changes in ({'truncated': True}, {'raw_expired': True}, {'compressed': True},
                        {'status': 403}, {'error': 'robots.txt: accès interdit'}):
            with self.subTest(changes=changes):
                result = analyze_front(page(body, **changes))
                self.assertEqual(result['findings'], [])
                self.assertEqual(result['triage']['state'], 'unknown')
        self.assertEqual(codes(analyze_front(page(body + '<p>' + NORMAL_TEXT * 30 + '</p>'))), ['php_runtime_error'])
        self.assertEqual(analyze_front(page(body + '<div>' * (MAX_DEPTH + 1)))['triage']['state'], 'unknown')
        attribute = '<main><article><div data-warning="' + escape(pair, quote=True) + '">' + NORMAL_TEXT + '</div></article></main>'
        self.assertEqual(analyze_front(page(attribute))['findings'], [])

    def test_main_article_php_stream_excludes_explicit_questions_answers_and_posts(self):
        pair = self.native_warning(12) + self.native_warning(13)
        for marker in ('class="dwqa-question"', 'class="DWQA-single-question"', 'class="question"',
                       'class="answer-content"', 'id="question-42"', 'class="post type-post status-publish"'):
            for article in ('<article ' + marker + '>{}</article>', '<article><div ' + marker + '>{}</div></article>'):
                body = '<h1>Undefined array key</h1><p>Utilisateur demande : sur son autre site, il obtient les sorties suivantes :</p>' + pair
                with self.subTest(marker=marker, wrapper=article):
                    result = analyze_front(page('<title>Company</title><main>' + article.format(body) + '</main>'))
                    self.assertEqual(result['findings'], [])

    def test_main_article_php_stream_excludes_bounded_schema_qa_and_editorial_types(self):
        pair = self.native_warning(12) + self.native_warning(13)
        for schema_type in ('Question', 'QAPage', 'Answer', 'DiscussionForumPosting', 'Article', 'BlogPosting', 'NewsArticle'):
            for prefix in ('http://schema.org/', 'https://schema.org/', 'HTTPS://SCHEMA.ORG/'):
                itemtype = prefix + schema_type.swapcase()
                for body in ('<article itemscope itemtype="' + itemtype + '"><h1>Undefined array key</h1>' + pair + '</article>',
                             '<article><div itemtype="' + itemtype + '"><h1>Undefined array key</h1>' + pair + '</div></article>'):
                    with self.subTest(itemtype=itemtype, descendant=body.startswith('<article><div')):
                        result = analyze_front(page('<title>Company</title><main>' + body + '</main>'))
                        self.assertEqual(result['findings'], [])
        oversized = '<main><article itemtype="' + 'x' * 5000 + '">' + pair + '</article></main>'
        result = analyze_front(page(oversized))
        self.assertEqual(result['findings'], [])
        self.assertEqual(result['triage']['state'], 'unknown')

    def test_long_public_native_diagnostics_are_dated_bounded_and_non_mutating(self):
        body = ('<title>Le livre de notre entreprise</title><h1>Notre livre</h1><p>' + NORMAL_TEXT * 35 + '</p>'
                + self.native_warning(57) + self.native_warning(58))
        digest = hashlib.sha256(body.encode()).hexdigest()
        original = page(body, sha256=digest, fetched_at='2026-11-25T18:18:04+00:00')
        before = deepcopy(original)
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            result = analyze_front(original)
        self.assertEqual(codes(result), ['php_runtime_error'])
        self.assertEqual(len(result['findings'][0]['evidence']), 2)
        self.assertEqual(result['public_state']['coverage'], 'complete')
        self.assertEqual(result['observed_at'], before['fetched_at'])
        self.assertEqual(original, before)
        self.assertEqual(original['sha256'], digest)

    def test_long_native_rule_never_admits_plain_messages_duplicates_or_incomplete_pages(self):
        long_text = '<p>' + NORMAL_TEXT * 35 + '</p>'
        for message in (
            '<p>Warning: Undefined array key id in /srv/site/example.php on line 57</p>'
            '<p>Warning: Undefined array key name in /srv/site/example.php on line 58</p>',
            '<p>Fatal error: Uncaught Error in /srv/site/example.php on line 57</p>',
            '<p>Error establishing a database connection</p>',
            '<p>Il y a eu une erreur critique sur ce site.</p>',
            '<p>Briefly unavailable for scheduled maintenance.</p>',
            self.native_warning(366) * 2,
            self.native_warning(366) + self.native_warning('0366'),
        ):
            for html in (long_text + message, message + long_text):
                with self.subTest(message=message[:100], message_at_start=html.startswith(message)):
                    self.assertEqual(analyze_front(page(html))['findings'], [])
        native = self.native_warning(57) + self.native_warning(58)
        for html in (native + '<p>' + 'x' * (MAX_VISIBLE_CHARS + 1) + '</p>',
                     long_text + native + '<div>' * (MAX_DEPTH + 1)):
            result = analyze_front(page(html))
            self.assertEqual(result['findings'], [])
            self.assertEqual(result['triage']['state'], 'unknown')
        self.assertEqual(analyze_front(page('<script>' + native + '</script>'))['triage']['state'], 'unknown')
        for changes in ({'truncated': True}, {'raw_expired': True}, {'compressed': True},
                        {'status': 403}, {'error': 'robots.txt: accès interdit'}):
            with self.subTest(changes=changes):
                result = analyze_front(page(long_text + native, **changes))
                self.assertEqual(result['findings'], [])
                self.assertEqual(result['triage']['state'], 'unknown')
        challenged = analyze_front(page('<title>Just a moment...</title>' + long_text + native))
        self.assertEqual(challenged['findings'], [])
        self.assertEqual(challenged['triage']['state'], 'unknown')
        self.assertEqual(challenged['public_state']['state'], 'blocked')

    def test_long_native_rule_preserves_qa_editorial_heading_and_quotation_guards(self):
        long_text = '<p>' + NORMAL_TEXT * 35 + '</p>'
        native = self.native_warning(57) + self.native_warning(58)
        for opening, closing in (
            ('<article>', '</article>'),
            ('<main><article class="dwqa-question">', '</article></main>'),
            ('<main><div itemtype="https://schema.org/QAPage">', '</div></main>'),
            ('<main><div itemtype="http://schema.org/BlogPosting">', '</div></main>'),
            ('<main><article class="type-post">', '</article></main>'),
            ('<main><article><blockquote>', '</blockquote></article></main>'),
            ('<main><article><pre>', '</pre></article></main>'),
            ('<main><article><code>', '</code></article></main>'),
            ('<main><article><div hidden>', '</div></article></main>'),
            ('<main><article><div style="display:none">', '</div></article></main>'),
            ('<main><article><template>', '</template></article></main>'),
        ):
            with self.subTest(opening=opening):
                result = analyze_front(page('<title>Company</title>' + opening + long_text + native + closing))
                self.assertEqual(result['findings'], [])
        for extra in ('<h1>Troubleshooting WordPress</h1>', '<p>Nous expliquons ces messages :</p>', '<p>«</p>'):
            with self.subTest(extra=extra):
                result = analyze_front(page('<title>Company</title><main><article>' + long_text + extra + native + '</article></main>'))
                self.assertEqual(result['findings'], [])

    def test_long_native_rule_excludes_copied_logs_after_the_short_page_boundary(self):
        long_text = '<p>' + NORMAL_TEXT * 35 + '</p>'
        native = self.native_warning(57) + self.native_warning(58)
        for introduction in ('<p>Copie des messages de diagnostic PHP :</p>',
                             '<p>Exemples de diagnostics reçus :</p>',
                             '<p>Nous expliquons ce message :</p>',
                             '<p>«</p>', '<p>“</p>', '<p>"</p>'):
            for opening, closing in (('', ''), ('<main><article>', '</article></main>')):
                with self.subTest(introduction=introduction, opening=opening):
                    result = analyze_front(page('<title>Company</title>' + opening + long_text
                                                + introduction + native + closing))
                    self.assertEqual(result['findings'], [])

    def test_passive_dated_contract_is_json_serializable_without_mutation(self):
        value = page('<title>Entreprise &amp; Compagnie</title><script>fetch("https://evil.example/");eval("bad")</script>'
                     '<a href="javascript:alert(1)">Contact</a><p>' + NORMAL_TEXT + '</p>')
        original = deepcopy(value)
        with patch("socket.create_connection", side_effect=AssertionError("No network")), patch("builtins.eval", side_effect=AssertionError("No execution")):
            result = analyze_front(value)
        self.assertEqual(value, original)
        self.assertEqual(result["analyzer_version"], FRONT_ANALYZER_VERSION)
        self.assertEqual(result["source_url"], value["final_url"])
        self.assertEqual(result["observed_at"], value["fetched_at"])
        self.assertEqual(result["title"], "Entreprise & Compagnie")
        self.assertEqual(result["triage"]["state"], "no_signal")
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["public_state"]["coverage"], "complete")
        self.assertNotIn("text", result)
        self.assertNotIn("vulnerabilities", result)
        json.dumps(result)

    def test_http_errors_are_url_observations_without_compromise_verdict(self):
        for status in (500, 502, 503, 504, 599, 404, 410):
            with self.subTest(status=status):
                result = analyze_front(page('<h1>Hacked by Someone</h1>', status=status))
                self.assertEqual(codes(result), ["http_server_error" if status >= 500 else "http_page_missing"])
                self.assertEqual(result["findings"][0]["category"], "availability")
                self.assertEqual(result["findings"][0]["confidence"], "observed")
                self.assertEqual(result["findings"][0]["evidence"][0]["value"], str(status))
                self.assertEqual(result["triage"]["state"], "needs_review")
                self.assertEqual(result["public_state"]["state"], "http_error")

    def test_refusals_and_collection_failures_are_unknown_even_with_fake_error_body(self):
        cases = [
            {"status": 403}, {"status": 401}, {"status": 407}, {"status": 429},
            {"error": "robots.txt: accès interdit"}, {"error": "DNS resolution failed"},
            {"error": "TLS certificate verification failed"}, {"error": "timeout"},
            {"error": "redirection interne non autorisée"}, {"external_redirect": True},
            {"raw_expired": True}, {"truncated": True}, {"compressed": True},
            {"content_type": "application/json"}, {"status": 206}, {"status": None},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                result = analyze_front(page('<h1>Error establishing a database connection</h1>', **overrides))
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])
                self.assertNotEqual(result["public_state"]["state"], "observable")

    def test_http_status_is_not_promoted_when_collection_was_not_observed(self):
        for overrides in ({"error": "TLS failure"}, {"external_redirect": True}):
            result = analyze_front(page(status=503, **overrides))
            self.assertEqual(result["triage"]["state"], "unknown")
            self.assertEqual(result["findings"], [])

    def test_challenge_is_blocked_instead_of_front_error(self):
        for html in ('<title>Just a moment...</title><p>There has been a critical error on this website.</p>',
                     '<title>Verify you are human</title>',
                     '<script src="/cdn-cgi/challenge-platform/test.js"></script><p>Verifying your browser</p>'):
            result = analyze_front(page(html))
            self.assertEqual(result["public_state"]["state"], "blocked")
            self.assertEqual(result["triage"]["state"], "unknown")
            self.assertEqual(result["findings"], [])

    def test_wordpress_database_and_critical_messages_are_runtime_observations(self):
        cases = (
            ("Error establishing a database connection", "wordpress_database_error"),
            ("Error establishing database connection", "wordpress_database_error"),
            ("Erreur lors de la connexion à la base de données", "wordpress_database_error"),
            ("There has been a critical error on this website. Please check your site admin email inbox for instructions.", "wordpress_critical_error"),
            ("Une erreur critique est survenue sur ce site. En apprendre plus.", "wordpress_critical_error"),
            ("Il y a eu une erreur critique sur ce site. En apprendre plus sur le débogage de WordPress.", "wordpress_critical_error"),
        )
        for message, code in cases:
            with self.subTest(message=message):
                result = analyze_front(page(f'<h1>{message}</h1>'))
                self.assertEqual(codes(result), [code])
                finding = result["findings"][0]
                self.assertEqual(finding["category"], "runtime_error")
                self.assertEqual(finding["confidence"], "observed")
                self.assertIn("cause non établie", finding["summary"])
                self.assertEqual(result["triage"]["state"], "needs_review")
                self.assertTrue(finding["evidence"][0]["locator"].startswith("line:"))

    def test_french_wp_die_message_is_observed_under_http200_but_not_in_an_editorial(self):
        message = 'Il y a eu une erreur critique sur ce site.'
        result = analyze_front(page('<title>WordPress &gt; Erreur</title><body id="error-page"><div class="wp-die-message"><p>' + message + '</p></div></body>'))
        self.assertEqual(result['analyzer_version'], FRONT_ANALYZER_VERSION)
        self.assertEqual(codes(result), ['wordpress_critical_error'])
        self.assertEqual(result['public_state']['status'], 200)
        for html in ('<title>Comment corriger une erreur WordPress</title><p>' + message + '</p>',
                     '<article><h1>' + message + '</h1><p>' + NORMAL_TEXT + '</p></article>',
                     '<p>Exemple de message : « ' + message + ' »</p>',
                     '<blockquote>' + message + '</blockquote><p>' + NORMAL_TEXT + '</p>'):
            with self.subTest(html=html):
                self.assertEqual(analyze_front(page(html))['findings'], [])

    def test_php_diagnostics_across_markup_are_recognized_but_plain_warning_is_not(self):
        cases = (
            '<b>Fatal error</b>: Uncaught Error: Call to undefined function test() in /srv/index.php on line 42',
            'PHP Parse error: syntax error, unexpected token in /srv/index.php on line 4',
            'Warning: require_once(/srv/file.php): Failed to open stream in /srv/index.php on line 4',
        )
        for html in cases:
            with self.subTest(html=html):
                result = analyze_front(page(html))
                self.assertEqual(codes(result), ["php_runtime_error"])
        result = analyze_front(page('<h1>Warning: travaux sur notre route</h1><p>' + NORMAL_TEXT + '</p>'))
        self.assertEqual(result["findings"], [])

    def test_quoted_editorial_and_testimonial_errors_do_not_describe_the_host(self):
        message = 'Error establishing a database connection'
        for opening, closing in (
            ('<article><h1>', '</h1></article>'), ('<pre>', '</pre>'), ('<code>', '</code>'),
            ('<blockquote>', '</blockquote>'), ('<q>', '</q>'), ('<samp>', '</samp>'),
            ('<section class="testimonial"><p>', '</p></section>'),
            ('<div id="temoignages"><p>', '</p></div>'), ('<aside class="comment"><p>', '</p></aside>'),
            ('<div hidden>', '</div>'), ('<script>', '</script>'), ('<noscript>', '</noscript>'),
            ('<template>', '</template>'), ('<nav>', '</nav>'), ('<footer>', '</footer>'),
        ):
            with self.subTest(opening=opening):
                result = analyze_front(page(opening + message + closing + '<p>' + NORMAL_TEXT + '</p>'))
                self.assertEqual(result["findings"], [])
                self.assertEqual(result["triage"]["state"], "no_signal")

    def test_unmarked_discussion_and_quotation_are_not_error_pages(self):
        for text in (
            'Nous expliquons ce message : Error establishing a database connection et sa réparation.',
            'Exemple : There has been a critical error on this website.',
            '« Error establishing a database connection »',
            '"Fatal error: Uncaught Error in /srv/example.php on line 4"',
        ):
            with self.subTest(text=text):
                self.assertEqual(analyze_front(page('<p>' + text + '</p>'))["findings"], [])

    def test_how_to_title_and_long_ordinary_content_suppress_runtime_diagnosis(self):
        for prefix in ('<title>Comment corriger une erreur WordPress</title>', '<h1>How to fix WordPress errors</h1>'):
            result = analyze_front(page(prefix + '<p>There has been a critical error on this website.</p>'))
            self.assertEqual(result["findings"], [])
        result = analyze_front(page('<p>Error establishing a database connection</p><p>' + NORMAL_TEXT * 30 + '</p>'))
        self.assertEqual(result["findings"], [])

    def test_maintenance_is_an_observed_message_without_a_hacked_verdict(self):
        for html in ('<h1>Site en maintenance</h1>',
                     '<h1>Maintenance en cours.</h1><p>Nous revenons prochainement.</p>',
                     '<p>Briefly unavailable for scheduled maintenance. Check back in a minute.</p>',
                     '<p>Indisponibilité temporaire pour cause de maintenance. Veuillez réessayer dans un instant.</p>'):
            with self.subTest(html=html):
                result = analyze_front(page(html))
                self.assertEqual(codes(result), ["maintenance_message"])
                self.assertEqual(result["findings"][0]["severity"], "info")
                self.assertEqual(result["findings"][0]["category"], "availability")
                self.assertEqual(result["triage"]["state"], "needs_review")
        result = analyze_front(page('<h1>Maintenance WordPress à Lyon</h1><p>Nous proposons une maintenance en cours de contrat.</p><p>' + NORMAL_TEXT + '</p>'))
        self.assertEqual(result["findings"], [])
        result = analyze_front(page('<p>Nous expliquons ce message : Briefly unavailable for scheduled maintenance.</p>'))
        self.assertEqual(result["findings"], [])

    def test_soft_200_error_is_declarative_and_url_specific(self):
        for heading in ('404 Page not found', 'Page introuvable', '500 Internal Server Error', 'Service unavailable'):
            with self.subTest(heading=heading):
                result = analyze_front(page('<title>' + heading + '</title><h1>' + heading + '</h1>'))
                self.assertEqual(codes(result), ["declared_error_page"])
                self.assertEqual(result["public_state"]["status"], 200)
                self.assertIn("déclaratif", result["findings"][0]["summary"])
        for html in ('<article><h1>404 Page not found</h1><p>' + NORMAL_TEXT + '</p></article>',
                     '<h1>404 Page not found : comment réparer cette erreur</h1>',
                     '<title>404 Engineering</title><h1>404 Engineering</h1><p>' + NORMAL_TEXT + '</p>'):
            self.assertEqual(analyze_front(page(html))["findings"], [])

    def test_localized_missing_page_messages_keep_exact_dated_http200_evidence(self):
        for title, heading in (('Page non trouvée - Entreprise de fixture', 'La page ne peut pas être trouvée.'),
                               ('PAGE NON TROUVEE', 'Page indisponible'),
                               ('Entreprise', 'cette page n’existe pas'),
                               ("Cette page n'existe pas", 'Accueil')):
            with self.subTest(title=title, heading=heading):
                original = page('<title>' + title + '</title><h1>' + heading + '</h1>')
                result = analyze_front(original)
                self.assertEqual(codes(result), ['declared_error_page'])
                self.assertEqual(result['public_state']['status'], 200)
                self.assertEqual(result['observed_at'], original['fetched_at'])
                self.assertEqual(result['findings'][0]['confidence'], 'observed')
        for html in ('<title>Comment corriger une page non trouvée</title><h1>Page non trouvée</h1>',
                     '<h1 hidden>Cette page n’existe pas</h1><p>' + NORMAL_TEXT + '</p>',
                     '<article><h1>Page non trouvée</h1><p>' + NORMAL_TEXT + '</p></article>',
                     '<blockquote><h1>Cette page n’existe pas</h1></blockquote><p>' + NORMAL_TEXT + '</p>',
                     '<h1>Page non trouvée : exemple de message</h1><p>' + NORMAL_TEXT + '</p>'):
            with self.subTest(html=html):
                self.assertEqual(analyze_front(page(html))['findings'], [])

    def test_long_footer_soft404_requires_both_title_and_visible_h1_corroboration(self):
        footer = '<footer>' + NORMAL_TEXT * 30 + '</footer>'
        result = analyze_front(page('<title>Page non trouvée - Entreprise de fixture</title><main><h1>404</h1></main>' + footer))
        self.assertEqual(codes(result), ['declared_error_page'])
        self.assertEqual([row['kind'] for row in result['findings'][0]['evidence']], ['page_title', 'heading'])
        for title, heading in (('Page non trouvée', '<h1>Bienvenue</h1>'),
                               ('Entreprise', '<h1>Page non trouvée</h1>'),
                               ('Page non trouvée', '<h1 hidden>404</h1>'),
                               ('Page non trouvée', '<article><h1>404</h1></article>'),
                               ('Page non trouvée', '<blockquote><h1>404</h1></blockquote>'),
                               ('Comment corriger une page non trouvée', '<h1>404</h1>'),
                               ('404 - Produit de fixture', '<h1>404</h1>'),
                               ('404', '<h1>404</h1>'),
                               ('500 Internal Server Error', '<h1>500 Internal Server Error</h1>'),
                               ('Maintenance en cours', '<h1>Maintenance en cours</h1>'),
                               ('WordPress', '<h1>Il y a eu une erreur critique sur ce site.</h1>')):
            with self.subTest(title=title, heading=heading):
                self.assertEqual(analyze_front(page('<title>' + title + '</title>' + heading + footer))['findings'], [])
        incomplete = analyze_front(page('<title>Page non trouvée</title><h1>404</h1>' + footer, truncated=True))
        self.assertEqual(incomplete['triage']['state'], 'unknown')
        self.assertEqual(incomplete['findings'], [])
        limited = analyze_front(page('<title>Page non trouvée</title><h1>404</h1>' + '<div>' * (MAX_DEPTH + 1)))
        self.assertEqual(limited['triage']['state'], 'unknown')
        self.assertEqual(limited['findings'], [])

    def test_defacement_claim_is_only_a_weak_prominent_review_indicator(self):
        for html in ('<title>Hacked by Example</title><h1>Notice</h1>',
                     '<h1>Defaced by Example</h1>', '<h1>Site piraté par Example</h1>'):
            with self.subTest(html=html):
                result = analyze_front(page(html))
                self.assertEqual(codes(result), ["defacement_claim"])
                self.assertEqual(result["findings"][0]["category"], "review")
                self.assertEqual(result["findings"][0]["confidence"], "weak")
                self.assertEqual(result["triage"]["state"], "needs_review")
        for html in ('<article><h1>Hacked by Example</h1></article>', '<p>Hacked by Example</p>',
                     '<title>How to remove hacked by Example</title>',
                     '<h1><code>Hacked by Example</code></h1>', '<h1><span hidden>Hacked by Example</span>Bienvenue</h1>'):
            self.assertEqual(analyze_front(page(html))["findings"], [])

    def test_casino_and_medical_content_alone_are_not_compromise_indicators(self):
        for title, text in (
            ('Casino municipal', 'Notre casino propose des tables de poker et des machines à sous.'),
            ('Centre médical', 'Viagra et Cialis : renseignements médicaux sur prescription et suivi des patients.'),
        ):
            html = f'<title>{title}</title><h1>{title}</h1><p>{text}</p>'
            html += ''.join(f'<a href="https://partner{i}.example/">{text}</a>' for i in range(5))
            result = analyze_front(page(html))
            self.assertEqual(result["findings"], [])
            self.assertEqual(result["triage"]["state"], "no_signal")

    def test_multiple_inline_hidden_spam_links_require_review_not_a_verdict(self):
        html = '<p>' + NORMAL_TEXT + '</p><div style="display: none !important">'
        html += ''.join(f'<a href="https://spam{i % 3}.example/{i}">Buy cheap viagra casino</a>' for i in range(10))
        result = analyze_front(page(html + '</div>'))
        self.assertEqual(codes(result), ["hidden_external_link_cluster"])
        finding = result["findings"][0]
        self.assertEqual(finding["category"], "review")
        self.assertEqual(finding["confidence"], "weak")
        self.assertEqual(len(finding["evidence"]), MAX_EVIDENCE)
        self.assertEqual(finding["evidence"][0]["kind"], "inline_hidden_link")
        self.assertTrue(all(item["locator"].endswith("@href") for item in finding["evidence"]))

    def test_single_medical_link_internal_links_aria_and_quoted_links_are_not_spam_clusters(self):
        cases = (
            '<a hidden href="https://medical.example/">Viagra</a>',
            ''.join(f'<a hidden href="/medicament/{i}">Viagra</a>' for i in range(6)),
            ''.join(f'<a aria-hidden="true" href="https://partner{i}.example/">Casino</a>' for i in range(6)),
            '<pre>' + ''.join(f'<a hidden href="https://partner{i}.example/">Casino</a>' for i in range(6)) + '</pre>',
            ''.join(f'<a hidden href="javascript:alert({i})">Casino</a>' for i in range(6)),
            ''.join(f'<a hidden href="https://same.example/{i}">Casino</a>' for i in range(6)),
        )
        for links in cases:
            with self.subTest(links=links[:80]):
                result = analyze_front(page('<p>' + NORMAL_TEXT + '</p>' + links))
                self.assertEqual(result["findings"], [])

    def test_empty_minimal_and_javascript_shells_remain_unknown(self):
        for html in ('', '   ', '<title>Application</title><div id="app"></div><script src="/app.js"></script>',
                     '<html><body><img src="/logo.jpg"></body></html>', '<h1>Bonjour</h1>'):
            with self.subTest(html=html):
                result = analyze_front(page(html))
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])

    def test_large_svg_srcdoc_and_embedded_data_are_not_text_coverage_limits(self):
        html = '<svg><path d="' + 'M1 2 ' * 1200 + '"></path></svg>'
        html += '<iframe srcdoc="' + 'Error establishing a database connection ' * 150 + '"></iframe>'
        html += '<script src="data:text/javascript,' + 'eval(1);' * 1000 + '"></script>'
        html += '<img src="data:image/svg+xml,' + 'M1 2 ' * 1200 + '">'
        html += '<p>' + NORMAL_TEXT + '</p>'
        with patch("socket.create_connection", side_effect=AssertionError("No fetch")), patch("builtins.eval", side_effect=AssertionError("No execution")):
            result = analyze_front(page(html))
            assets = critical_assets(page(html))
        self.assertEqual(result["triage"]["state"], "no_signal")
        self.assertEqual(result["findings"], [])
        self.assertEqual(assets, [])
        self.assertEqual({(row["tag"], row["attribute"]) for row in result["ignored_attributes"]},
                         {("path", "d"), ("iframe", "srcdoc"), ("script", "src"), ("img", "src")})
        self.assertTrue(all("value" not in row for row in result["ignored_attributes"]))

    def test_oversized_visibility_editorial_and_url_attributes_remain_unknown(self):
        cases = (
            '<div style="' + 'x' * 5000 + ';display:none">Error establishing a database connection</div>',
            '<div class="' + 'x' * 5000 + ' testimonial">Error establishing a database connection</div>',
            '<div id="' + 'x' * 5000 + '">Error establishing a database connection</div>',
            '<a href="https://client.example/' + 'x' * 5000 + '">Example</a>',
            '<script src="/app.js" type="' + 'x' * 5000 + '"></script>',
            '<link rel="stylesheet" href="https://client.example/' + 'x' * 5000 + '">',
        )
        for html in cases:
            with self.subTest(html=html[:50]):
                result = analyze_front(page(html + '<p>' + NORMAL_TEXT + '</p>'))
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["findings"], [])
                self.assertEqual(result["public_state"]["state"], "partial")
                self.assertEqual(critical_assets(page(html)), [])

    def test_versions_assets_and_security_advertising_never_become_vulnerabilities(self):
        html = '<meta name="generator" content="WordPress 1.0"><script src="/wp-content/plugins/old/main.js?ver=1.0"></script>'
        html += '<h1>Réparation de sites piratés</h1><p>' + NORMAL_TEXT + '</p>'
        result = analyze_front(page(html))
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["triage"]["state"], "no_signal")

    def test_all_parser_limits_produce_unknown_and_bounded_results(self):
        cases = (
            '<p>' + 'x' * MAX_CHARS + '</p>',
            '<span>' * (MAX_DEPTH + 1) + 'Fatal error: example',
            '<br>' * (MAX_NODES + 1),
            '<p>' + 'x' * (MAX_VISIBLE_CHARS + 1) + '</p>',
            '<p>text</p>' * (MAX_RECORDS + 1),
            '<a href="/' + 'x' * 5000 + '">Link</a>' + NORMAL_TEXT,
            ''.join(f'<a href="/{i}">link</a>' for i in range(MAX_ANCHORS + 1)),
        )
        for html in cases:
            with self.subTest(size=len(html)):
                result = analyze_front(page(html))
                self.assertEqual(result["triage"]["state"], "unknown")
                self.assertEqual(result["public_state"]["state"], "partial")
                self.assertEqual(result["findings"], [])
                self.assertLessEqual(len(result["title"]), MAX_EVIDENCE_CHARS)
                self.assertLessEqual(len(result["findings"]), MAX_FINDINGS)

    def test_asset_candidates_are_one_local_stylesheet_then_one_non_tracking_script(self):
        html = '''<head><link rel="stylesheet" href="/theme/style.css#cache">
        <link rel="stylesheet" href="/theme/style.css"><link rel="stylesheet" href="/other.css">
        <script src="/js/analytics.js"></script><script src="https://remote.example/ad.js"></script>
        <script src="https://www.client.example/app.js" defer></script><script src="/second.js"></script></head>'''
        with patch("socket.create_connection", side_effect=AssertionError("No fetch")):
            selected = critical_assets(page(html))
        self.assertEqual([(item["kind"], item["url"]) for item in selected], [
            ("stylesheet", "https://client.example/theme/style.css"), ("script", "https://www.client.example/app.js")])
        self.assertTrue(all(item["source_url"] == "https://client.example/" for item in selected))
        self.assertTrue(all(item["locator"].startswith("line:") for item in selected))
        self.assertEqual(critical_assets(page(html), max_assets=1), selected[:1])
        self.assertEqual(critical_assets(page(html), max_assets=0), [])
        self.assertEqual(critical_assets(page(html), max_assets=50), selected)

    def test_external_base_and_non_executable_examples_do_not_expand_asset_perimeter(self):
        html = '''<head><base href="https://external.example/">
        <link rel="stylesheet" href="/external.css"><script src="/external.js"></script>
        <link rel="stylesheet" href="https://client.example/local.css"></head>
        <!-- <script src="https://client.example/comment.js"></script> -->
        <pre><script src="https://client.example/example.js"></script></pre>
        <article><script src="https://client.example/tutorial.js"></script></article>
        <script type="application/ld+json" src="https://client.example/data.json"></script>
        <script>fetch('/inline.js')</script><script src="javascript:alert(1)"></script>
        <script src="https://user:secret@client.example/credentials.js"></script>
        <script src="https://client.example:8443/otherport.js"></script>
        <link rel="stylesheet" media="print" href="https://client.example/print.css">
        <link rel="stylesheet" disabled href="https://client.example/disabled.css">'''
        selected = critical_assets(page(html))
        self.assertEqual([item["url"] for item in selected], ["https://client.example/local.css"])
        for overrides in ({"status": 403}, {"truncated": True}, {"raw_expired": True}, {"external_redirect": True}):
            with self.subTest(overrides=overrides):
                self.assertEqual(critical_assets(page(html, **overrides)), [])

    def test_asset_selector_ignores_malformed_base_and_honors_parse_bounds(self):
        selected = critical_assets(page('<base href="http://["><script src="/main.js"></script>'))
        self.assertEqual([item["url"] for item in selected], ["https://client.example/main.js"])
        self.assertEqual(critical_assets(page('<script src="/main.js"></script><p>' + 'x' * (MAX_VISIBLE_CHARS + 1) + '</p>')), [])


if __name__ == "__main__":
    unittest.main()
