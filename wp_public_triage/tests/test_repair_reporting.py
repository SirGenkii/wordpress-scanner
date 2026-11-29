"""Priorités de revue, preuves intactes et exports inertes, sans réseau."""
from copy import deepcopy
import csv
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.repair_reporting import context_from_store, export_repair_report, main, prepare_repair_report
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.storage import Store, now


DATE = "2026-11-26T17:00:00+00:00"


def signal(url, code="http_page_missing", *, observation_id=10, anchor=None, evidence=None):
    value = {"site_id": 1, "url": url, "observed_at": DATE, "observation_id": observation_id,
             "channel": "path_check", "findings": [{"code": code, "summary": "Constat daté ; cause inconnue.",
                                                        "evidence": evidence or []}], "link_proofs": []}
    if anchor is not None:
        value["link_proofs"].append({"id": 20, "evidence": {"kind": "published_internal_link", "url": url,
            "href_exact": url + "#ancre", "anchor": anchor, "source_url": "https://source.example/",
            "source_observed_at": DATE, "source_sha256": "f" * 64, "source_observation_id": 2,
            "locator": "line:20:4/a@href"}})
    return value


def case(site_id, signals, *, roles=None, wordpress_state="current_detected"):
    return {"canonical_site_id": site_id, "site_ids": [site_id], "sites": [f"https://client-{site_id}.example"],
            "roles": roles if roles is not None else ["client"],
            "wordpress": [{"site_id": site_id, "state": wordpress_state, "proof": {
                "url": f"https://client-{site_id}.example/", "observed_at": "2026-11-25T10:00:00+00:00",
                "observation_id": site_id, "state": "detected", "analyzer_version": "technology-3",
                "evidence": [{"kind": "generator", "value": "WordPress 6.7", "locator": "line:1:0/meta"}]}}],
            "signals": signals}


def report(cases):
    return {"version": "wordpress-anomaly-1", "generated_at": DATE, "max_age_hours": 48,
            "summary": {"count": len(cases), "probable_wordpress_sites": 4}, "sites": cases,
            "excluded": [{"site_id": 999, "url": "https://unproved.example/", "reason": "wordpress_not_detected"}],
            "limitations": ["Preuves datées ; observation distincte de sa cause."], "network_calls": 0}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs))


class RepairReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        network = patch("socket.create_connection", side_effect=AssertionError("No network in reporting"))
        network.start()
        self.addCleanup(network.stop)

    def export(self, value, output="report"):
        with patch("wp_public_triage.repair_reporting.wordpress_anomaly_report",
                   side_effect=AssertionError("Never recompute a supplied checkpoint")), \
                patch("wp_public_triage.storage.Store", side_effect=AssertionError("Pure export must not open SQLite")):
            return export_repair_report(value, self.root / output)

    def test_categories_are_exclusive_with_server_first_and_use_url_or_published_anchor(self):
        value = report([
            case(1, [signal("https://one.example/contact/"), signal("https://one.example/other/", "php_runtime_error")]),
            case(2, [signal("https://two.example/contact-2/")]),
            case(3, [signal("https://three.example/a-propos/")]),
            case(4, [signal("https://four.example/opaque-17/", anchor="Réserver un rendez-vous")]),
            case(5, [signal("https://five.example/opaque/", "declared_error_page", anchor="Demander un devis")]),
            case(6, [signal("https://six.example/", "main_document_http_error", evidence=[{"status": 503}])]),
            case(7, [signal("https://seven.example/mentions-legales/", anchor="Conditions générales de service")]),
            case(8, [signal("https://eight.example/", "maintenance_message")]),
        ])
        result = self.export(value)
        groups = {group["category"]: group["canonical_site_ids"] for group in result["presentation"]["groups"]}
        self.assertEqual(groups, {"server_runtime": [1, 6], "important_page": [2, 4, 5],
                                  "other_page": [3, 7], "declared_maintenance": [], "other_public": [8]})
        self.assertEqual(sum(len(ids) for ids in groups.values()), 8)
        profiles = {row["canonical_site_id"]: row for row in result["presentation"]["cases"]}
        self.assertEqual(profiles[1]["categories"], ["server_runtime", "important_page"])
        self.assertEqual(profiles[4]["business_contexts"][0]["inferred_from"][0]["basis"], "published_anchor")
        self.assertEqual(profiles[2]["business_contexts"][0]["inferred_from"][0]["basis"], "url_path")
        html = (self.root / "report/index.html").read_text()
        self.assertLess(html.index('1 · Erreur serveur'), html.index('2 · Contact'))
        self.assertIn('ne signifie pas cause', html)
        self.assertIn('n’établit pas un formulaire bloqué', html)

    def test_canonical_duplicates_roles_alias_variants_and_all_provenances_are_preserved(self):
        first_signal = signal("http://client.example/contact", anchor="Contact", observation_id=10)
        variant = signal("https://www.client.example/contact/", "wordpress_critical_error", observation_id=11)
        second_source = deepcopy(first_signal)
        second_source["link_proofs"][0]["evidence"]["source_url"] = "https://second-source.example/"
        second_source["link_proofs"][0]["evidence"]["source_observation_id"] = 3
        original = case(1, [first_signal], roles=["client"], wordpress_state="historical_detected")
        duplicate = case(1, [variant, second_source], roles=["agency"], wordpress_state="alias_historical_detected")
        duplicate["site_ids"] = [2]
        duplicate["sites"] = ["https://www.client.example"]
        value = report([original, duplicate])
        before = deepcopy(value)
        result = self.export(value)
        self.assertEqual(value, before)
        self.assertEqual(result["presentation"]["count"], 1)
        profile = result["presentation"]["cases"][0]
        self.assertEqual(profile["site_ids"], [1, 2])
        self.assertEqual(profile["roles"], ["client", "agency"])
        self.assertEqual(profile["url_count"], 2)
        self.assertEqual(profile["source_case_indexes"], [0, 1])
        self.assertEqual(result["presentation"]["role_counts"], {"client": 1, "agency": 1})
        exported = json.loads((self.root / "report/repairs.json").read_text())
        exported.pop("repair_presentation")
        self.assertEqual(exported, value)
        with (self.root / "report/repairs.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nombre_urls"], "2")
        with (self.root / "report/observations.csv").open(newline="") as stream:
            observations = list(csv.DictReader(stream))
        self.assertEqual(len(observations), 3)
        html = (self.root / "report/index.html").read_text()
        self.assertIn("https://second-source.example/", html)
        self.assertIn("CMS actuel indéterminé", html)
        self.assertIn("WordPress 6.7", html)
        self.assertEqual(html.count('<article>'), 1)

    def test_one_exact_url_with_several_observations_is_still_single_url(self):
        one = signal("https://client.example/service/", observation_id=20)
        another = {**deepcopy(one), "observation_id": 21}
        result = self.export(report([case(1, [one, another])]))
        self.assertEqual(result["presentation"]["single_url_sites"], 1)
        profile = result["presentation"]["cases"][0]
        self.assertEqual(profile["url_count"], 1)
        self.assertEqual(profile["scope"], "Une seule URL signalée")
        with (self.root / "report/observations.csv").open(newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 2)

    def test_anchor_from_an_unrelated_url_or_non_publication_is_not_business_evidence(self):
        one = signal("https://client.example/about/", anchor="Contact")
        one["link_proofs"][0]["evidence"]["url"] = "https://client.example/elsewhere/"
        two = signal("https://second.example/about/", anchor="Commander")
        two["link_proofs"][0]["evidence"]["kind"] = "explicit_refresh"
        result = prepare_repair_report(report([case(1, [one]), case(2, [two])]))
        self.assertEqual([row["category"] for row in result["repair_presentation"]["cases"]], ["other_page"] * 2)

    def test_special_pages_are_recognized_without_query_parameter_or_host_false_positives(self):
        paths = ("/devis/", "/rendez-vous/", "/réservation/", "/commander/", "/nos-prestations/", "/services/")
        cases = [case(i, [signal("https://client.example" + path)]) for i, path in enumerate(paths, 1)]
        cases += [case(10, [signal("https://contact.example/about/?next=commande")])]
        result = prepare_repair_report(report(cases))["repair_presentation"]
        by_id = {row["canonical_site_id"]: row["category"] for row in result["cases"]}
        self.assertTrue(all(by_id[i] == "important_page" for i in range(1, 7)))
        self.assertEqual(by_id[10], "other_page")

    def test_unsafe_urls_and_collected_markup_are_inert_and_csv_formulas_neutralized(self):
        unsafe = ("javascript:alert(1)", "https://user:password@host.example/contact", "data:text/html,<script>x</script>",
                  "https://broken.example/\ncontact", "https://[invalid/", "//relative.example/")
        cases = [case(i, [signal(url, anchor='<script>alert(1)</script>')]) for i, url in enumerate(unsafe, 1)]
        safe = case(20, [signal('https://safe.example/contact/?x="onmouseover=<img src=x>')])
        safe["signals"][0]["findings"][0]["summary"] = '=HYPERLINK("https://unsafe.example")'
        safe["sites"] = ["=SUM(1,2)"]
        safe["wordpress"][0]["proof"]["evidence"][0]["value"] = '<img src=x onerror=alert(1)>'
        value = report(cases + [safe])
        value["limitations"].append('<script src="https://evil.example/"></script>')
        before = deepcopy(value)
        self.export(value)
        html = (self.root / "report/index.html").read_text()
        self.assertNotIn('<script', html)
        self.assertNotIn('<img', html)
        self.assertIn('&lt;img', html)
        self.assertIn("default-src 'none'; style-src 'unsafe-inline'", html)
        parsed = Links(); parsed.feed(html)
        for link in parsed.links:
            self.assertTrue(link["href"].startswith(("http://", "https://")))
            self.assertNotIn("user:password@", link["href"])
            self.assertNotIn("\n", link["href"])
            self.assertEqual(link["target"], "_blank")
            self.assertIn("noopener", link["rel"])
        with (self.root / "report/repairs.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(next(row for row in rows if row["site_id_canonique"] == "20")["sites"], "'=SUM(1,2)")
        with (self.root / "report/observations.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(next(row for row in rows if row["site_id_canonique"] == "20")["constats"].startswith("'="))
        self.assertEqual(value, before)

    def test_empty_report_exports_headers_and_does_not_promote_excluded_cases(self):
        value = report([])
        result = self.export(value)
        self.assertEqual(result["presentation"]["count"], 0)
        self.assertEqual(result["source_summary"], value["summary"])
        self.assertIn('Aucun dossier strict', (self.root / "report/index.html").read_text())
        self.assertEqual(len((self.root / "report/repairs.csv").read_text().splitlines()), 1)
        output = json.loads((self.root / "report/repairs.json").read_text())
        self.assertEqual(output["excluded"], value["excluded"])

    def test_missing_canonical_identity_cannot_create_an_inferred_group(self):
        bad = case(1, [signal("https://client.example/")])
        del bad["canonical_site_id"]
        with self.assertRaises(ValueError):
            self.export(report([bad]))
        self.assertFalse((self.root / "report").exists())

    def test_ui_is_concise_translated_and_folded_without_changing_json_or_csv_values(self):
        states = ('current_detected', 'historical_detected', 'path_detected', 'alias_historical_detected')
        value = report([case(i, [signal(f'https://client-{i}.example/contact/', 'php_runtime_error')],
                             roles=['client', 'agency'], wordpress_state=state)
                        for i, state in enumerate(states, 1)])
        before = deepcopy(value)
        self.export(value)
        html = (self.root / 'report/index.html').read_text()
        self.assertIn('<strong>4 sites à vérifier</strong>', html)
        self.assertIn('<details><summary>Lire la méthode et les limites</summary>', html)
        self.assertNotIn('<details open><summary>Lire la méthode', html)
        self.assertIn('Site client | Site d’agence', html)
        self.assertNotIn('identifiant canonique', html)
        self.assertNotIn('sites canoniques', html)
        self.assertNotIn('path_check', html)
        self.assertNotIn('php_runtime_error', html)
        for state in states:
            self.assertNotIn(state, html)
        for label in ('WordPress détecté', 'Preuve historique de WordPress',
                      'WordPress détecté sur une page', 'Preuve WordPress via un alias'):
            self.assertIn(label, html)
        exported = json.loads((self.root / 'report/repairs.json').read_text())
        exported.pop('repair_presentation')
        self.assertEqual(exported, value)
        with (self.root / 'report/repairs.csv').open(newline='') as stream:
            self.assertEqual([row['wordpress_etats'] for row in csv.DictReader(stream)], list(states))
        self.assertEqual(value, before)
        self.export(report([case(10, [signal('https://single.example/contact/')])]), output='single')
        single = (self.root / 'single/index.html').read_text()
        self.assertIn('<strong>1 site à vérifier</strong>', single)
        self.assertIn('en erreur (1 site)</h2>', single)
        self.assertNotIn('(1 sites)', single)

    def test_cli_input_uses_exact_checkpoint_without_opening_database(self):
        value = report([case(1, [signal("https://client.example/contact/")])])
        path = self.root / "input.json"; path.write_text(json.dumps(value))
        with patch("wp_public_triage.storage.Store", side_effect=AssertionError("Input mode has no DB")), \
                patch("wp_public_triage.repair_reporting.wordpress_anomaly_report", side_effect=AssertionError("No recomputation")), \
                patch("builtins.print"):
            self.assertEqual(main(["--input", str(path), "--output", str(self.root / "cli")]), 0)
        exported = json.loads((self.root / "cli/repairs.json").read_text())
        exported.pop("repair_presentation")
        self.assertEqual(exported, value)

    def test_cli_database_is_read_only_and_does_not_mutate_corpus(self):
        path = self.root / "corpus.sqlite3"
        with Store(path) as store:
            before = store.rows("SELECT * FROM metadata")
        def checkpoint(reader, **kwargs):
            self.assertTrue(reader.readonly)
            self.assertEqual(kwargs["max_age_hours"], 48)
            with self.assertRaises(sqlite3.OperationalError):
                reader.db.execute("UPDATE metadata SET value='changed' WHERE key='schema_version'")
            return report([])
        with patch("wp_public_triage.repair_reporting.wordpress_anomaly_report", side_effect=checkpoint), patch("builtins.print"):
            self.assertEqual(main(["--db", str(path), "--output", str(self.root / "cli-db")]), 0)
        with Store(path, readonly=True) as reader:
            self.assertEqual(reader.rows("SELECT * FROM metadata"), before)

    def maintenance_fixture(self, body='Briefly unavailable for scheduled maintenance. Check back in a minute.', **changes):
        path = self.root / (str(len(list(self.root.glob('*-maintenance.sqlite3')))) + '-maintenance.sqlite3')
        url = 'https://maintenance.example/'
        with Store(path) as store:
            batch = store.create_batch(configuration(), source='import')
            with store.transaction():
                agency = store.agency('https://agency.example/', 'Agence de fixture')
                task = store.enqueue(batch, agency, url, 'client')
            page = {'requested_url': url, 'final_url': url, 'profile': 'direct', 'status': 503,
                    'fetched_at': now(), 'content_type': 'text/html; charset=utf-8', 'text': body,
                    'sha256': hashlib.sha256(body.encode()).hexdigest(), 'truncated': False,
                    'compressed': False, **changes}
            oid = record_page(store, store.one('SELECT * FROM tasks WHERE id=?', (task,)), page)
            item = signal(url, 'http_server_error', observation_id=oid, evidence=[{'kind': 'http_status', 'value': '503'}])
            item['observed_at'] = page['fetched_at']
            value = report([case(1, [item])])
        return path, value, page

    def test_verified_503_maintenance_is_deprioritized_with_exact_context_and_raw_evidence_intact(self):
        path, value, page = self.maintenance_fixture()
        original = deepcopy(value)
        with Store(path, readonly=True) as reader:
            changes = reader.db.total_changes
            contexts = context_from_store(reader, value)
            self.assertEqual(reader.db.total_changes, changes)
        self.assertEqual(len(contexts), 1)
        context = contexts[0]
        self.assertEqual(context['sha256'], page['sha256'])
        self.assertEqual(context['observed_at'], page['fetched_at'])
        self.assertEqual(context['source_url'], page['final_url'])
        self.assertEqual(context['retry_after_state'], 'unknown_not_captured')
        more = case(2, [signal('https://other.example/contact/')])
        value['sites'].append(more)
        result = export_repair_report(value, self.root / 'maintenance-report', observation_context=contexts)
        by_id = {item['canonical_site_id']: item for item in result['presentation']['cases']}
        self.assertEqual(by_id[1]['category'], 'declared_maintenance')
        self.assertTrue(by_id[1]['only_declared_maintenance'])
        self.assertEqual(result['presentation']['cases'][0]['canonical_site_id'], 2)
        raw = json.loads((self.root / 'maintenance-report/repairs.json').read_text())
        raw.pop('repair_presentation')
        self.assertEqual(raw, value)
        self.assertEqual(value['sites'][0], original['sites'][0])
        html = (self.root / 'maintenance-report/index.html').read_text()
        self.assertIn('Indisponibilité déclarée à recontrôler', html)
        self.assertIn(page['sha256'], html)
        self.assertIn('Durée et caractère prévu non établis', html)
        self.assertIn('inconnu, en-tête non capturé', html)
        self.assertEqual(prepare_repair_report(value)['repair_presentation']['cases'][0]['category'], 'server_runtime')

    def test_tutorial_quote_hidden_or_overlong_maintenance_text_cannot_deprioritize(self):
        phrase = 'Briefly unavailable for scheduled maintenance. Check back in a minute.'
        for body in ('<blockquote>' + phrase + '</blockquote>', '<pre>' + phrase + '</pre>',
                     '<p>« ' + phrase + ' »</p>', '<p>Exemple de message : ' + phrase + '</p>',
                     '<title>Tutoriel WordPress</title><p>' + phrase + '</p>',
                     '<div hidden>' + phrase + '</div><p>Contenu habituel</p>',
                     '<h1 style="display:none">' + phrase + '</h1><p>Contenu habituel</p>',
                     '<blockquote><title>Site en maintenance</title></blockquote><p>Contenu habituel</p>',
                     '<div class="question">' + phrase + '</div>',
                     '<h2>Site en maintenance</h2>', '<h3>' + phrase + '</h3>',
                     '<h2><strong>' + phrase + '</strong></h2><p>Contenu habituel</p>',
                     phrase + '<p>' + 'x' * 2600 + '</p>'):
            path, value, _ = self.maintenance_fixture(body)
            with self.subTest(body=body[:80]), Store(path, readonly=True) as reader:
                self.assertEqual(context_from_store(reader, value), [])

    def test_expired_partial_external_or_non_503_context_is_ignored(self):
        for changes in ({'raw_expired': True}, {'truncated': True}, {'compressed': True},
                        {'error': 'TLS failure'}, {'external_redirect': True}, {'challenge': True},
                        {'status': 500}, {'status': 200}, {'sha256': '0' * 64},
                        {'requested_url': 'https://other.example/'}, {'final_url': 'https://other.example/'},
                        {'profile': 'mobile'}, {'content_type': 'application/json'}):
            path, value, _ = self.maintenance_fixture(**changes)
            with self.subTest(changes=changes), Store(path, readonly=True) as reader:
                self.assertEqual(context_from_store(reader, value), [])
        path, value, _ = self.maintenance_fixture()
        with Store(path) as writer:
            writer.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00'")
            writer.db.commit()
        with Store(path, readonly=True) as reader:
            self.assertEqual(context_from_store(reader, value), [])

    def test_observation_id_url_date_hash_and_channel_must_match_without_browser_id_collision(self):
        path, value, _ = self.maintenance_fixture()
        for updates in ({'observation_id': 999}, {'url': 'https://other.example/'},
                        {'observed_at': '2000-01-01T00:00:00+00:00'}, {'sha256': '0' * 64},
                        {'observation_sha256': '0' * 64}, {'channel': 'browser'}):
            mismatched = deepcopy(value)
            mismatched['sites'][0]['signals'][0].update(updates)
            with self.subTest(updates=updates), Store(path, readonly=True) as reader:
                self.assertEqual(context_from_store(reader, mismatched), [])
        with Store(path, readonly=True) as reader:
            context = context_from_store(reader, value)
        stale = deepcopy(value)
        stale['sites'][0]['signals'][0]['observed_at'] = '2000-01-01T00:00:00+00:00'
        result = prepare_repair_report(stale, observation_context=context)
        self.assertEqual(result['repair_presentation']['cases'][0]['category'], 'server_runtime')
        external = deepcopy(context)
        external[0]['source_url'] = 'https://external.example/'
        result = prepare_repair_report(value, observation_context=external)
        self.assertEqual(result['repair_presentation']['cases'][0]['category'], 'server_runtime')

    def test_another_real_incident_keeps_original_priority_even_with_maintenance_context(self):
        path, value, _ = self.maintenance_fixture()
        with Store(path, readonly=True) as reader:
            contexts = context_from_store(reader, value)
        for extra in (signal('https://maintenance.example/contact/', 'http_page_missing'),
                      signal('https://maintenance.example/contact/', 'http_server_error', evidence=[{'value': '500'}]),
                      signal('https://maintenance.example/commande/', 'php_runtime_error')):
            original = deepcopy(value)
            original['sites'][0]['signals'].append(extra)
            result = prepare_repair_report(original, observation_context=contexts)['repair_presentation']['cases'][0]
            self.assertEqual(result['category'], 'server_runtime')
            self.assertFalse(result['only_declared_maintenance'])
            self.assertEqual(len(result['maintenance_declarations']), 1)

    def test_visible_title_h1_and_captured_retry_after_remain_explicit_observations(self):
        for body in ('<title>Site en maintenance</title><p>Nous revenons bientôt.</p>',
                     '<h1>Site en maintenance</h1><p>Nous revenons bientôt.</p>'):
            path, value, _ = self.maintenance_fixture(body, retry_after='120')
            with Store(path, readonly=True) as reader:
                contexts = context_from_store(reader, value)
            self.assertEqual(len(contexts), 1)
            self.assertEqual(contexts[0]['retry_after_state'], 'captured')
            self.assertEqual(contexts[0]['retry_after'], '120')

    def test_cli_database_context_is_used_while_input_snapshot_stays_context_free(self):
        path, value, _ = self.maintenance_fixture()
        with patch('wp_public_triage.repair_reporting.wordpress_anomaly_report', return_value=value), patch('builtins.print'):
            self.assertEqual(main(['--db', str(path), '--output', str(self.root / 'db-context')]), 0)
        data = json.loads((self.root / 'db-context/repairs.json').read_text())
        self.assertEqual(data['repair_presentation']['cases'][0]['category'], 'declared_maintenance')
        source = self.root / 'without-context.json'; source.write_text(json.dumps(value))
        with patch('wp_public_triage.repair_reporting.context_from_store', side_effect=AssertionError('No DB context for input')), patch('builtins.print'):
            self.assertEqual(main(['--input', str(source), '--output', str(self.root / 'input-context')]), 0)
        data = json.loads((self.root / 'input-context/repairs.json').read_text())
        self.assertEqual(data['repair_presentation']['cases'][0]['category'], 'server_runtime')


if __name__ == "__main__":
    unittest.main()
