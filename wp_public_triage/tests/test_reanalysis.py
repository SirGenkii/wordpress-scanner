"""Une correction d'attribution ne supprime ni preuves ni décisions humaines."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.exporting import export_batch
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.qualification import qualify_batch
from wp_public_triage.reanalysis import reextract_batch
from wp_public_triage.references import EXTRACTOR_VERSION, extract_page
from wp_public_triage.storage import Store, dumps


class ReanalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "triage.sqlite3")
        self.batch = self.store.create_batch(configuration(), source="import")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def previous_extraction(self, html, ref, kind="agency", source_url="https://agency.example/contact/"):
        with self.store.transaction():
            agency = self.store.agency("https://agency.example/", "Agence")
            task = self.store.enqueue(self.batch, agency, source_url, kind)
            page = {"status": 200, "requested_url": source_url, "final_url": source_url,
                    "text": html, "fetched_at": "2026-11-20T00:00:00Z", "redirects": []}
            cursor = self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                          (task, page["fetched_at"], dumps(page), dumps({"extractor_version": ref.get("extractor_version", "legacy-fixture"), "references": [ref]}), "2030-01-01"))
            observation = cursor.lastrowid
            self.store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (task,))
            relation = self.store.claim(agency, observation, ref)
            if ref.get("url"):
                self.store.enqueue(self.batch, agency, ref["url"], "client", parent_task_id=task, evidence=ref)
        return relation, observation

    def test_video_exclusion_keeps_original_claim_review_and_observation_date(self):
        url = 'https://customer-fixture.cloudflarestream.com/' + 'a' * 32 + '/watch'
        ref = {'url': url, 'href': url, 'locator': 'legacy', 'client_name': 'Film Alpha',
               'state': 'candidate', 'context': 'Film de présentation', 'extractor_version': 'references-12'}
        html = f'<h1>Nos réalisations</h1><article><h2>Film Alpha</h2><a href="{url}">Visiter le site</a></article>'
        relation, observation = self.previous_extraction(html, ref, 'portfolio', 'https://agency.example/realisations/')
        self.store.review(relation, 'ambiguous', 'Fixture à préserver')
        before_claim = self.store.one('SELECT * FROM claims WHERE observation_id=?', (observation,))
        before_reviews = self.store.rows('SELECT * FROM reviews')
        before_page = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
        with patch('socket.create_connection', side_effect=AssertionError('Aucun réseau')):
            result = reextract_batch(self.store, self.batch)
        self.assertEqual(result['network_calls'], 0)
        self.assertEqual(self.store.one('SELECT * FROM claims WHERE id=?', (before_claim['id'],)), before_claim)
        self.assertEqual(self.store.rows('SELECT * FROM reviews'), before_reviews)
        self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), before_page)
        self.assertEqual(self.store.one('SELECT state FROM claim_assessments WHERE claim_id=? ORDER BY id DESC', (before_claim['id'],))['state'], 'excluded')
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE kind='client'")['state'], 'skipped')
        self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_ecoindex_badge_reanalysis_keeps_rejected_review_raw_source_and_opaque_query(self):
        target = 'https://bff.ecoindex.fr/redirect/?url=https%3A%2F%2Fclient.example#score'
        ref = {'url': target, 'href': target, 'locator': 'legacy', 'client_name': 'EcoIndex',
               'state': 'candidate', 'extractor_version': 'references-16'}
        html = f'<main><h1>LE PROJET</h1><section><a href="{target}">Voir le score EcoIndex →</a></section></main>'
        relation, observation = self.previous_extraction(html, ref, 'project', 'https://agency.example/portfolio/client/')
        self.store.review(relation, 'rejected', 'Exclusion humaine historique à conserver')
        before = {table: self.store.rows('SELECT * FROM ' + table + ' ORDER BY id')
                  for table in ('sites', 'relations', 'claims', 'reviews')}
        raw = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            result = reextract_batch(self.store, self.batch)
        self.assertEqual(result['network_calls'], 0)
        for table, rows in before.items():
            self.assertEqual(self.store.rows('SELECT * FROM ' + table + ' ORDER BY id'), rows)
        self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), raw)
        self.assertEqual(self.store.one('SELECT state FROM claim_assessments ORDER BY id DESC')['state'], 'excluded')
        extraction = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
        proof = next(link for link in extraction['ignored_links'] if link['reason'] == 'ecoindex_score_badge_resource')
        self.assertEqual(proof['href'], target)
        self.assertEqual(proof['url'], target)
        self.assertFalse(any(row['identity_key'] == 'https://client.example' for row in self.store.rows('SELECT * FROM sites')))
        self.assertEqual(self.store.one('SELECT state FROM tasks WHERE kind=\'client\'')['state'], 'skipped')
        self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_websitecarbon_badge_reanalysis_preserves_accepted_review_and_original_claim(self):
        target = 'https://www.websitecarbon.com/website/client-example/'
        ref = {'url': target, 'href': target, 'locator': 'legacy', 'client_name': 'Website Carbon',
               'state': 'candidate', 'extractor_version': 'references-16'}
        html = f'''<main><h1>LE PROJET</h1><div class="eco-score-card"><h2>Website Carbon</h2>
        <a class="carbon-badge-official" href="{target}">A 0.06g CO₂ par visite</a></div></main>'''
        relation, observation = self.previous_extraction(html, ref, 'project', 'https://agency.example/portfolio/carbon/')
        self.store.review(relation, 'accepted', 'Revue humaine historique à conserver')
        before = {table: self.store.rows('SELECT * FROM ' + table + ' ORDER BY id')
                  for table in ('sites', 'relations', 'claims', 'reviews')}
        raw = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            self.assertEqual(reextract_batch(self.store, self.batch)['network_calls'], 0)
        for table, rows in before.items():
            self.assertEqual(self.store.rows('SELECT * FROM ' + table + ' ORDER BY id'), rows)
        self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), raw)
        self.assertEqual(self.store.one('SELECT state FROM claim_assessments ORDER BY id DESC')['state'], 'excluded')
        extraction = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
        self.assertTrue(any(link['url'] == target and link['reason'] == 'websitecarbon_score_badge_resource'
                            for link in extraction['ignored_links']))
        self.assertEqual(self.store.one('SELECT decision FROM reviews')['decision'], 'accepted')
        self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_waze_navigation_reanalysis_keeps_original_claim_review_date_and_opaque_query(self):
        target = 'https://waze.com/ul?q=330%20Av.%20Exemple%2082000%20Montauban&navigate=yes'
        ref = {'url': target, 'href': target, 'locator': 'legacy', 'client_name': 'Coordonnées',
               'state': 'candidate', 'extractor_version': 'references-17'}
        html = f'<main><h1>LE PROJET</h1><div><a href="{target}">330 Av. Exemple 82000 Montauban</a></div></main>'
        relation, observation = self.previous_extraction(html, ref, 'project', 'https://agency.example/projets/client/')
        self.store.review(relation, 'rejected', 'Exclusion humaine historique à conserver')
        before = {table: self.store.rows('SELECT * FROM ' + table + ' ORDER BY id')
                  for table in ('sites', 'relations', 'claims', 'reviews')}
        raw = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            self.assertEqual(reextract_batch(self.store, self.batch)['network_calls'], 0)
        for table, rows in before.items():
            self.assertEqual(self.store.rows('SELECT * FROM ' + table + ' ORDER BY id'), rows)
        self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), raw)
        self.assertEqual(self.store.one('SELECT state FROM claim_assessments ORDER BY id DESC')['state'], 'excluded')
        extraction = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
        proof = next(link for link in extraction['ignored_links'] if link['reason'] == 'navigation_map_resource')
        self.assertEqual(proof['href'], target)
        self.assertEqual(proof['url'], target)
        self.assertEqual(self.store.one('SELECT state FROM tasks WHERE kind=\'client\'')['state'], 'skipped')
        self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_vimeo_clip_is_excluded_from_a_wordpress_case_without_network(self):
        url = 'https://vimeo.com/119771506'
        ref = {'url': url, 'href': url, 'locator': 'legacy', 'client_name': 'Consulter la vidéo',
               'state': 'candidate', 'extractor_version': 'references-13'}
        html = f'<title>Mutuelle Alpha : usine de sites WordPress</title><main><h1>Mutuelle Alpha</h1><p>Création de sites WordPress.</p><a href="{url}">Consulter la vidéo</a></main>'
        _, observation = self.previous_extraction(html, ref, 'project', 'https://agency.example/references/mutuelle/')
        before = self.store.one('SELECT * FROM claims WHERE observation_id=?', (observation,))
        with patch('socket.create_connection', side_effect=AssertionError('Aucun réseau')):
            self.assertEqual(reextract_batch(self.store, self.batch)['network_calls'], 0)
        self.assertEqual(self.store.one('SELECT * FROM claims WHERE id=?', (before['id'],)), before)
        self.assertEqual(self.store.one('SELECT state FROM claim_assessments WHERE claim_id=? ORDER BY id DESC', (before['id'],))['state'], 'excluded')
        new = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
        self.assertFalse(any(r.get('url') == url for r in new['references']))
        self.assertTrue(any(r['url'] == url and r['reason'] == 'video_player_resource' for r in new['ignored_links']))

    def test_contextual_resources_keep_original_claims_reviews_and_source_dates(self):
        cases = [
            ('https://wordpress.tv/2020/03/04/multisite-talk/?lang=fr#video',
             '<p>Découvrir la conférence <a href="{url}">de Camille Exemple</a> sur ce projet.</p>',
             'conference_video_citation'),
            ('https://cahiersdescharges.com/telechargement/exemple/?format=doc#details',
             '<div class="card"><p>Nos ressources utiles</p><div><p>Téléchargement : '
             '<a href="{url}">Cahier des charges pour créer un site web</a></p></div></div>',
             'useful_resource_section'),
        ]
        for index, (url, body, reason) in enumerate(cases):
            with self.subTest(reason=reason):
                ref = {'url': url, 'href': url, 'locator': 'legacy', 'client_name': 'Ressource Alpha',
                       'state': 'candidate', 'extractor_version': 'references-14'}
                html = '<main><h1>LE PROJET</h1>' + body.format(url=url) + '</main>'
                relation, observation = self.previous_extraction(
                    html, ref, 'project', f'https://agency.example/references/resource-{index}/')
                self.store.review(relation, 'ambiguous', 'Décision historique à préserver')
                original = self.store.one('SELECT * FROM claims WHERE observation_id=?', (observation,))
                before = {table: self.store.rows('SELECT * FROM ' + table + ' ORDER BY id')
                          for table in ('sites', 'relations', 'reviews')}
                before_page = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
                with patch('socket.create_connection', side_effect=AssertionError('Aucun réseau')):
                    self.assertEqual(reextract_batch(self.store, self.batch)['network_calls'], 0)
                for table, rows in before.items():
                    self.assertEqual(self.store.rows('SELECT * FROM ' + table + ' ORDER BY id'), rows)
                self.assertEqual(self.store.one('SELECT * FROM claims WHERE id=?', (original['id'],)), original)
                self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), before_page)
                self.assertEqual(self.store.one('SELECT state FROM claim_assessments WHERE claim_id=? ORDER BY id DESC', (original['id'],))['state'], 'excluded')
                self.assertEqual(self.store.one('SELECT state FROM tasks WHERE url=? AND kind=\'client\'', (url,))['state'], 'skipped')
                extraction = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
                self.assertFalse(any(link.get('url') == url for link in extraction['references']))
                proof = next(link for link in extraction['ignored_links'] if link['url'] == url)
                self.assertEqual(proof['reason'], reason)
                self.assertEqual(proof['href'], url)
                self.assertTrue(proof['locator'] and proof['context'])
                self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_tool_and_label_reanalysis_preserves_rejected_reviews_exact_urls_and_raw_source(self):
        cases = [
            ('https://yoast.com/get-yoast-seo-premium/?gclid=fixture#details',
             '<p>Le site a été développé sous WordPress, avec paramétrage SEO via '
             '<strong><a href="{url}">Yoast SEO</a></strong>.</p>', 'seo_tool_citation'),
            ('https://www.enseignementsup-recherche.gouv.fr/fr/criteres-du-label-exemple-123?lang=fr#conditions',
             '<p>Les projets sont portés dans le cadre du label « '
             '<a href="{url}">Science Exemple</a> ».</p>', 'label_criteria_citation'),
        ]
        for index, (url, fragment, reason) in enumerate(cases):
            with self.subTest(reason=reason):
                html = '<main><h1>LE PROJET</h1>' + fragment.format(url=url) + '</main>'
                old = {'url': url, 'href': url, 'locator': 'legacy', 'client_name': 'Ressource citée',
                       'state': 'candidate', 'extractor_version': 'references-15'}
                relation, observation = self.previous_extraction(
                    html, old, 'project', f'https://agency.example/project/citation-{index}/')
                self.store.review(relation, 'rejected', 'Exclusion humaine historique à conserver')
                before = {table: self.store.rows('SELECT * FROM ' + table + ' ORDER BY id')
                          for table in ('sites', 'relations', 'claims', 'reviews')}
                raw = self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,))
                with patch('socket.create_connection', side_effect=AssertionError('Aucun réseau')):
                    result = reextract_batch(self.store, self.batch)
                self.assertEqual(result['network_calls'], 0)
                for table, rows in before.items():
                    self.assertEqual(self.store.rows('SELECT * FROM ' + table + ' ORDER BY id'), rows)
                self.assertEqual(self.store.one('SELECT page_json,observed_at FROM observations WHERE id=?', (observation,)), raw)
                claim = next(row for row in before['claims'] if row['observation_id'] == observation)
                self.assertEqual(self.store.one('SELECT state FROM claim_assessments WHERE claim_id=? ORDER BY id DESC', (claim['id'],))['state'], 'excluded')
                self.assertEqual(self.store.one('SELECT state FROM tasks WHERE kind=\'client\' AND url=?', (url,))['state'], 'skipped')
                extraction = json.loads(self.store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
                proof = next(link for link in extraction['ignored_links'] if link['url'] == url)
                self.assertEqual(proof['reason'], reason)
                self.assertEqual(proof['href'], url)
                self.assertTrue(proof['locator'] and proof['context'])
                self.assertEqual(reextract_batch(self.store, self.batch)['observations_reanalyzed'], 0)

    def test_map_is_excluded_without_erasing_its_evidence_or_human_review(self):
        ref = {"url": "https://maps.app.goo.gl/fixture", "href": "https://maps.app.goo.gl/fixture", "locator": "legacy",
               "client_name": "Coordonnées", "state": "candidate", "context": "Plan d'accès", "extractor_version": "legacy-fixture"}
        html = "<section id='project-contact'><h2>Coordonnées</h2><a href='https://maps.app.goo.gl/fixture'>Voir sur Google Maps</a></section>"
        relation, observation = self.previous_extraction(html, ref)
        self.store.review(relation, "ambiguous", "Identité à vérifier")
        original = self.store.one("SELECT data_json FROM claims")["data_json"]
        with patch("socket.create_connection", side_effect=AssertionError("No network")):
            result = reextract_batch(self.store, self.batch)
        self.assertEqual(result["network_calls"], 0)
        self.assertEqual(result["observations_reanalyzed"], 1)
        self.assertEqual(self.store.one("SELECT data_json FROM claims")["data_json"], original)
        self.assertEqual(self.store.one("SELECT decision FROM reviews")["decision"], "ambiguous")
        self.assertEqual(self.store.one("SELECT state FROM claim_assessments")["state"], "excluded")
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE kind='client'")["state"], "skipped")
        self.assertEqual(json.loads(self.store.one("SELECT page_json FROM observations")["page_json"])["text"], html)
        self.assertEqual(len(self.store.rows("SELECT * FROM extraction_history")), 2)
        output = self.root / "export"
        export_batch(self.store, self.batch, output)
        with (output / "references.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 0)
        graph = json.loads((output / "corpus.json").read_text())
        self.assertEqual(graph["relations"][0]["automatic_state"], "excluded_after_reanalysis")
        self.assertEqual(len(graph["provenance"]["claim_assessments"]), 1)
        self.assertEqual(reextract_batch(self.store, self.batch)["observations_reanalyzed"], 0)

    def test_valid_reference_gets_new_analysis_and_retains_original_claim(self):
        ref = {"url": "https://client.example/", "href": "https://client.example/", "locator": "legacy",
               "client_name": "Client Exemple", "state": "candidate", "context": "Notre réalisation", "extractor_version": "legacy-fixture"}
        html = "<main><h1>Nos réalisations</h1><article class='project'><h2>Client Exemple</h2><p>Création du site WordPress pour notre client.</p><a href='https://client.example/'>Visiter le site</a></article></main>"
        relation, observation = self.previous_extraction(html, ref, "portfolio")
        reextract_batch(self.store, self.batch)
        self.assertEqual(len(self.store.rows("SELECT * FROM relations")), 1)
        self.assertGreaterEqual(len(self.store.rows("SELECT * FROM claims")), 2)
        output = self.root / "export"
        export_batch(self.store, self.batch, output)
        with (output / "references.csv").open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(rows)
        self.assertTrue(all(row["url_client_exacte"] == "https://client.example/" for row in rows))

    def test_v11_updates_resolved_claim_without_changing_identity_reviews_or_client_qualification(self):
        html = '''<title>Intranet Industrie Exemple</title><section><h2>Le contexte</h2>
        <p>Conseil UX et nouveau design pour l'outil intranet. Refonte de ce site intranet.</p>
        <a href="https://client.example/">Voir en ligne</a></section>'''
        source_url = "https://agency.example/realisations/intranet/"
        current = extract_page(source_url, html, city="Lyon", role="project")["references"][0]
        old_ref = {**current, "client_name": "Le contexte", "relationship_kind": "site_creation_claim",
                   "relationship_kinds": ["site_creation_claim"], "extractor_version": "references-10"}
        relation, source = self.previous_extraction(html, old_ref, "project", source_url)
        self.store.review(relation, "accepted", "Revue synthétique à préserver")
        client_task = self.store.one("SELECT * FROM tasks WHERE kind='client'")
        record_page(self.store, client_task, {"status": 200, "requested_url": client_task["url"], "final_url": client_task["url"],
                    "content_type": "text/html", "text": '<meta name="generator" content="WordPress 6.8"><h1>Industrie Exemple</h1>',
                    "fetched_at": "2026-11-20T01:00:00Z", "redirects": []})
        qualify_batch(self.store, self.batch)
        before = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("sites", "relations", "reviews", "technical_analyses")}
        original = self.store.rows("SELECT * FROM claims ORDER BY id")
        with patch("socket.create_connection", side_effect=AssertionError("No network")):
            result = reextract_batch(self.store, self.batch)
        self.assertEqual(result["extractor_version"], EXTRACTOR_VERSION)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table + " ORDER BY id"), rows)
        self.assertEqual(self.store.one("SELECT * FROM claims WHERE id=?", (original[0]["id"],)), original[0])
        latest = self.store.one("SELECT * FROM claims WHERE observation_id=? ORDER BY id DESC", (source,))
        ref = json.loads(latest["data_json"])
        self.assertEqual(latest["relation_id"], relation)
        self.assertIsNone(ref["client_name"])
        self.assertEqual(ref["relationship_kinds"], ["intranet_design_claim"])
        self.assertEqual(self.store.one("SELECT state FROM claim_assessments WHERE claim_id=? ORDER BY id DESC", (original[0]["id"],))["state"], "superseded")
        self.assertEqual(reextract_batch(self.store, self.batch)["observations_reanalyzed"], 0)

    def test_generic_unresolved_legacy_reference_is_excluded_without_new_unknown_identity(self):
        html = '<main><h1>LE PROJET</h1><p>Présentation générale, sans lien client identifié.</p></main>'
        ref = {"url": None, "href": "", "client_name": "LE PROJET", "state": "unresolved", "locator": "/main[1]", "extractor_version": "references-10"}
        relation, _ = self.previous_extraction(html, ref, "project", "https://agency.example/realisations/inconnu/")
        self.store.review(relation, "ambiguous", "Décision historique à conserver")
        original = self.store.rows("SELECT * FROM claims")
        reextract_batch(self.store, self.batch)
        self.assertEqual(self.store.rows("SELECT * FROM claims"), original)
        self.assertEqual(len(self.store.rows("SELECT * FROM relations")), 1)
        self.assertEqual(self.store.one("SELECT state FROM claim_assessments")["state"], "excluded")
        self.assertEqual(self.store.one("SELECT decision FROM reviews")["decision"], "ambiguous")

    def test_current_extraction_without_history_is_already_up_to_date(self):
        html = '<h1>Acme</h1><a href="https://client.example/">Voir le site</a>'
        source_url = "https://agency.example/realisations/acme/"
        ref = {**extract_page(source_url, html, role="project")["references"][0], "extractor_version": EXTRACTOR_VERSION}
        self.previous_extraction(html, ref, "project", source_url)
        self.assertEqual(reextract_batch(self.store, self.batch)["observations_reanalyzed"], 0)

    def test_review_resource_reanalysis_excludes_old_claim_without_deleting_review_or_site(self):
        target = "https://www.google.com/search?q=agency#lrd=place,1,,,"
        html = f'<section><h1>Nos Clients Témoignent</h1><p>Retrouvez les avis de nos clients.</p><a href="{target}">Avis Google</a></section>'
        ref = {"url": target, "href": target, "locator": "/section[1]/a[1]", "client_name": "Avis Google", "state": "candidate", "extractor_version": "references-11"}
        relation, observation = self.previous_extraction(html, ref, "project", "https://agency.example/realisations/avis/")
        self.store.review(relation, "ambiguous", "Décision historique à conserver")
        before = {table: self.store.rows("SELECT * FROM " + table + " ORDER BY id") for table in ("sites", "relations", "claims", "reviews")}
        with patch("socket.create_connection", side_effect=AssertionError("No network")):
            reextract_batch(self.store, self.batch)
        for table, records in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table + " ORDER BY id"), records)
        self.assertEqual(self.store.one("SELECT state FROM claim_assessments")["state"], "excluded")
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE kind='client'")["state"], "skipped")
        extraction = json.loads(self.store.one("SELECT extraction_json FROM observations WHERE id=?", (observation,))["extraction_json"])
        proof = next(link for link in extraction["ignored_links"] if link["reason"] == "review_search_resource")
        self.assertEqual(proof["href"], target)
        self.assertTrue(proof["locator"] and proof["context"])


if __name__ == "__main__":
    unittest.main()
