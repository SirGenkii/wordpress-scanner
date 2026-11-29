import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from references import extract_page


class ReferenceExtractionTests(unittest.TestCase):
    def extract(self, html, role="portfolio", url="https://agency.example/realisations/"):
        return extract_page(url, html, city="Lyon", role=role)

    def test_video_player_is_evidence_instead_of_a_client_website(self):
        urls = ['https://customer-fixture.cloudflarestream.com/' + 'a' * 32 + '/' + route + '?autoplay=true#video'
                for route in ('watch', 'iframe/')]
        urls += ['https://vimeo.com/119771506', 'https://player.vimeo.com/video/119771506?autoplay=true']
        for url in urls:
            html = f'<h1>Nos réalisations</h1><article><h2>Film Client Alpha</h2><p>Création pour notre client.</p><a href="{url}">Visiter le site</a></article>'
            data = self.extract(html)
            self.assertFalse(any(ref.get('url') == url for ref in data['references']))
            ignored = next(link for link in data['ignored_links'] if link['url'] == url)
            self.assertEqual(ignored['reason'], 'video_player_resource')
            self.assertEqual(ignored['href'], url)

    def test_video_rule_does_not_blacklist_company_hosts_or_other_routes(self):
        for url in ('https://studio-cloudflarestream.com/' + 'a' * 32 + '/watch',
                    'https://studio.cloudflarestream.com/realisations/',
                    'https://client.example/' + 'a' * 32 + '/watch',
                    'https://vimeo.com/', 'https://vimeo.com/enterprise',
                    'https://studio-vimeo.com/119771506'):
            data = self.extract(f'<h1>Nos réalisations</h1><article><h2>Studio Alpha</h2><p>Création du site.</p><a href="{url}">Visiter le site</a></article>')
            self.assertTrue(any(ref.get('url') == url and ref['state'] == 'candidate' for ref in data['references']))

    def test_waze_navigation_endpoint_with_address_or_directions_is_a_resource(self):
        target = 'https://waze.com/ul?q=330%20Av.%20Exemple%2082000%20Montauban&z=10&navigate=yes#trajet'
        for label in ('330 Av. Exemple 82000 Montauban', 'Toulouse 38 rue Exemple 31000', 'Itinéraire', 'Nous rejoindre'):
            with self.subTest(label=label):
                html = f'''<main><h1>Client Alpha</h1><div><h2>Coordonnées</h2>
                <a href="{target}">{label}</a></div><a href="https://client.example/">Visiter le site</a></main>'''
                data = self.extract(html, role='project', url='https://agency.example/projets/client/')
                self.assertEqual([ref['url'] for ref in data['references']], ['https://client.example/'])
                proof = next(link for link in data['ignored_links'] if link['url'] == target)
                self.assertEqual(proof['reason'], 'navigation_map_resource')
                self.assertEqual(proof['href'], target)
                self.assertTrue(proof['context'] and proof['locator'])

    def test_waze_company_clients_neighbours_and_unproved_navigation_are_preserved(self):
        cases = [('https://waze.com/', 'Visiter le site'),
                 ('https://waze.com/company/', 'Nous rejoindre'),
                 ('https://waze.com/ul-client?q=fixture&navigate=yes', 'Itinéraire'),
                 ('https://waze.com/ul?q=fixture', 'Itinéraire'),
                 ('https://waze.com/ul?navigate=yes', 'Itinéraire'),
                 ('https://waze.com/ul?q=fixture&navigate=no', 'Itinéraire'),
                 ('https://waze.com/ul?q=fixture&navigate=yes', 'Visiter le site'),
                 ('https://waze.com/ul?q=fixture&navigate=yes', 'Waze'),
                 ('https://waze.com.agency.example/ul?q=fixture&navigate=yes', 'Itinéraire')]
        for target, anchor in cases:
            with self.subTest(target=target, anchor=anchor):
                html = f'<main><h1>Waze, notre client</h1><p>Création du site.</p><a href="{target}">{anchor}</a></main>'
                data = self.extract(html, role='project', url='https://agency.example/projets/client/')
                self.assertTrue(any(ref['url'] == target for ref in data['references']))

    def test_waze_query_destination_is_never_a_new_discovery_or_network_permission(self):
        target = 'https://waze.com/ul?q=http%3A%2F%2F127.0.0.1%2Fadmin&navigate=yes'
        from unittest.mock import patch
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            data = self.extract(f'<article><h2>Client Alpha</h2><a href="{target}">Itinéraire</a></article>')
        self.assertFalse(any(ref.get('url') for ref in data['references']))
        self.assertTrue(any(link['url'] == target and link['reason'] == 'navigation_map_resource'
                            for link in data['ignored_links']))
        self.assertFalse(any('127.0.0.1' in link.get('url', '') for link in data['internal_links']))

    def test_ecoindex_score_endpoint_is_badge_evidence_and_keeps_direct_client_cta(self):
        target = 'https://bff.ecoindex.fr/redirect/?url=https%3A%2F%2Fclient.example#score'
        labels = ['Voir le score EcoIndex →', '<img src="/badge.svg" alt="Badge EcoIndex : score A">']
        for label in labels:
            with self.subTest(label=label):
                html = f'''<main><h1>Client Alpha</h1><section><h2>EcoIndex</h2>
                <a class="eco-badge-link" href="{target}">{label}</a></section>
                <a href="https://client.example/">Visiter le site</a></main>'''
                data = self.extract(html, role='project', url='https://agency.example/portfolio/client/')
                self.assertEqual([ref['url'] for ref in data['references']], ['https://client.example/'])
                proof = next(link for link in data['ignored_links'] if link['url'] == target)
                self.assertEqual(proof['reason'], 'ecoindex_score_badge_resource')
                self.assertEqual(proof['href'], target)
                self.assertTrue(proof['context'] and proof['locator'])
                self.assertFalse(any('url=https' in ref['url'] for ref in data['references']))

    def test_ecoindex_query_never_creates_a_client_even_when_it_names_a_private_destination(self):
        target = 'https://bff.ecoindex.fr/redirect/?url=http%3A%2F%2F127.0.0.1%2Fadmin'
        html = f'<h1>Nos réalisations</h1><article><h2>Client Alpha</h2><a href="{target}">Score EcoIndex</a></article>'
        from unittest.mock import patch
        with patch('socket.create_connection', side_effect=AssertionError('No network')):
            data = self.extract(html)
        self.assertFalse(any(ref.get('url') for ref in data['references']))
        self.assertTrue(any(link['url'] == target and link['reason'] == 'ecoindex_score_badge_resource'
                            for link in data['ignored_links']))
        self.assertFalse(any('127.0.0.1' in link.get('url', '') for link in data['internal_links']))

    def test_ecoindex_rule_requires_exact_endpoint_and_score_context_without_host_blacklist(self):
        cases = [('https://ecoindex.fr/', 'Voir le score EcoIndex'),
                 ('https://bff.ecoindex.fr/', 'Voir le score EcoIndex'),
                 ('https://bff.ecoindex.fr/redirect-client/?url=fixture', 'Voir le score EcoIndex'),
                 ('https://bff.ecoindex.fr/redirect/?other=fixture', 'Voir le score EcoIndex'),
                 ('https://bff.ecoindex.fr/redirect/?url=fixture', 'Visiter le site'),
                 ('https://bff.ecoindex.fr/redirect/?url=fixture', 'EcoIndex'),
                 ('https://bff.ecoindex.fr.agency.example/redirect/?url=fixture', 'Voir le score EcoIndex'),
                 ('https://client.example/redirect/?url=fixture', 'Voir le score EcoIndex')]
        for target, anchor in cases:
            with self.subTest(target=target, anchor=anchor):
                html = f'<main><h1>Client Alpha</h1><p>Création du site.</p><a href="{target}">{anchor}</a></main>'
                data = self.extract(html, role='project', url='https://agency.example/portfolio/client/')
                self.assertTrue(any(ref['url'] == target for ref in data['references']))

    def test_websitecarbon_grade_and_emissions_in_score_card_are_resource_evidence(self):
        target = 'https://www.websitecarbon.com/website/client-example/'
        for label in ('A 0.06g CO₂ par visite', 'B 0,08g CO₂ par visite', 'A+ 0.04g CO₂ par visite', 'E 0.31g CO₂ par visite'):
            with self.subTest(label=label):
                html = f'''<main><h1>Client Alpha</h1><div class="eco-scores">
                <div class="eco-score-card"><h2>Website Carbon</h2>
                <a class="carbon-badge-official" href="{target}">{label}</a></div></div>
                <a href="https://client.example/">Visiter le site</a></main>'''
                data = self.extract(html, role='project', url='https://agency.example/portfolio/client/')
                self.assertEqual([ref['url'] for ref in data['references']], ['https://client.example/'])
                proof = next(link for link in data['ignored_links'] if link['url'] == target)
                self.assertEqual(proof['reason'], 'websitecarbon_score_badge_resource')
                self.assertEqual(proof['href'], target)
                self.assertTrue(proof['context'] and proof['locator'])

    def test_websitecarbon_clients_neighbours_and_unproved_metric_contexts_are_preserved(self):
        cases = [('https://www.websitecarbon.com/', 'Visiter le site', 'eco-score-card', 'carbon-badge-official'),
                 ('https://www.websitecarbon.com/website/client-example/', 'Visiter le site', 'eco-score-card', 'carbon-badge-official'),
                 ('https://www.websitecarbon.com/website/client-example/', 'A 0.06g CO₂ par visite', 'client-card', 'client-link'),
                 ('https://www.websitecarbon.com/website-client/client-example/', 'A 0.06g CO₂ par visite', 'eco-score-card', 'carbon-badge-official'),
                 ('https://www.websitecarbon.com/website/client-example/child/', 'A 0.06g CO₂ par visite', 'eco-score-card', 'carbon-badge-official'),
                 ('https://www.websitecarbon.com/website/client-example/', 'B 0.08kg CO₂ par an', 'eco-score-card', 'carbon-badge-official'),
                 ('https://websitecarbon.com.client.example/website/client-example/', 'A 0.06g CO₂ par visite', 'eco-score-card', 'carbon-badge-official')]
        for target, anchor, card_class, link_class in cases:
            with self.subTest(target=target, anchor=anchor, card_class=card_class):
                html = f'''<main><h1>Website Carbon, notre client</h1><div class="{card_class}">
                <h2>Création du site pour Website Carbon</h2><a class="{link_class}" href="{target}">{anchor}</a>
                </div></main>'''
                data = self.extract(html, role='project', url='https://agency.example/portfolio/client/')
                self.assertTrue(any(ref['url'] == target for ref in data['references']))

    def test_dated_wordpress_talk_in_case_narrative_is_a_citation(self):
        target = 'http://wordpress.tv/2020/03/04/a-multisite-talk/?lang=fr#video'
        for anchor in ('de Camille Exemple', 'Découvrir la conférence'):
            with self.subTest(anchor=anchor):
                html = f'''<main><h1>Mutuelle Alpha</h1><p>Création du site WordPress.</p>
                <p>Découvrir la conférence <a href="{target}">{anchor}</a> sur ce projet.</p>
                <a href="https://mutuelle.example/">Voir le site</a></main>'''
                data = self.extract(html, role='project', url='https://agency.example/realisations/mutuelle/')
                self.assertEqual([ref['url'] for ref in data['references']], ['https://mutuelle.example/'])
                proof = next(link for link in data['ignored_links'] if link['url'] == target)
                self.assertEqual(proof['reason'], 'conference_video_citation')
                self.assertEqual(proof['href'], target)
                self.assertIn('conférence', proof['context'])
                self.assertTrue(proof['locator'])

    def test_talk_citation_rule_preserves_roots_neighboring_routes_and_client_ctas(self):
        cases = [('https://wordpress.tv/', 'Conférence et création du site.'),
                 ('https://wordpress.tv/enterprise/', 'Conférence et création du site.'),
                 ('https://wordpress.tv/2020/03/04/projet/', 'Création du site du client.'),
                 ('https://client.example/2020/03/04/projet/', 'Conférence et création du site.')]
        for target, context in cases:
            with self.subTest(target=target, context=context):
                html = f'<main><h1>Client Alpha</h1><p>{context} <a href="{target}">Visiter le site</a></p></main>'
                data = self.extract(html, role='project', url='https://agency.example/realisations/client/')
                self.assertTrue(any(ref['url'] == target and ref['state'] == 'candidate' for ref in data['references']))

    def test_useful_resource_block_does_not_claim_downloads_or_simulators_as_clients(self):
        download = 'https://cahiersdescharges.com/telechargement/exemple/?format=doc#details'
        simulator = 'https://publisher.example/simulateur/'
        for label_tag in ('p', 'h2'):
            with self.subTest(label_tag=label_tag):
                html = f'''<main><h1>Nos réalisations</h1>
                <div class="card"><div class="card-body"><{label_tag}>Nos ressources utiles</{label_tag}>
                <p>Allez plus loin avec nos ressources liées à ce projet !</p><div>
                <p><strong>Téléchargement :</strong> <a href="{download}">Cahier des charges pour créer un site web</a></p>
                <p><strong>Simulateur de prix :</strong> <a href="{simulator}">Combien coûte un site web ?</a></p>
                </div></div></div><article><h2>Client Alpha</h2><p>Création du site.</p>
                <a href="https://client.example/">Visiter le site</a></article></main>'''
                data = self.extract(html)
                self.assertEqual([ref['url'] for ref in data['references']], ['https://client.example/'])
                for target in (download, simulator):
                    proof = next(link for link in data['ignored_links'] if link['url'] == target)
                    self.assertEqual(proof['reason'], 'useful_resource_section')
                    self.assertEqual(proof['href'], target)
                    self.assertTrue(proof['context'] and proof['locator'])

    def test_useful_resources_rule_preserves_company_clients_and_separate_cards(self):
        for target in ('https://cahiersdescharges.com/',
                       'https://cahiersdescharges.com/telechargement/client/',
                       'https://publisher.example/simulateur/'):
            with self.subTest(target=target):
                html = f'''<main><h1>Nos réalisations</h1><section>
                <article><h2>Nos ressources utiles</h2><p>Documentation sans lien.</p></article>
                <article><h2>Client Alpha</h2><p>Création du site.</p>
                <a href="{target}">Visiter le site</a></article></section></main>'''
                data = self.extract(html)
                self.assertTrue(any(ref['url'] == target and ref['state'] == 'candidate' for ref in data['references']))

    def test_inline_seo_tool_citation_does_not_borrow_the_client_site_creation_claim(self):
        cases = [
            ('https://yoast.com/get-yoast-seo-premium/?gad_source=1&gclid=fixture#details', 'Yoast', 'paramétrage SEO via '),
            ('https://yoast.com/', 'Yoast SEO', 'optimisation SEO avec '),
            ('https://yoast.com/get-yoast-seo-premium/', 'Yoast SEO', 'paramétrage du référencement naturel via '),
        ]
        for target, anchor, prefix in cases:
            with self.subTest(target=target, anchor=anchor, prefix=prefix):
                html = f'''<main><h1>Client Alpha</h1><p>Le site a été développé sous WordPress,
                avec les modules nécessaires et le {prefix}<strong><a href="{target}">{anchor}</a></strong>.</p>
                <a href="https://client.example/">Visiter le site</a></main>'''
                data = self.extract(html, role='project', url='https://agency.example/project/client/')
                self.assertEqual([ref['url'] for ref in data['references']], ['https://client.example/'])
                proof = next(link for link in data['ignored_links'] if link['url'] == target)
                self.assertEqual(proof['reason'], 'seo_tool_citation')
                self.assertEqual(proof['href'], target)
                self.assertTrue(proof['locator'] and proof['context'])

    def test_seo_tool_rule_preserves_corporate_clients_and_nearby_routes_or_wording(self):
        cases = [
            ('https://yoast.com/', 'Yoast', 'Nous avons développé le site de '),
            ('https://yoast.com/get-yoast-seo-premium/', 'Visiter le site', 'Paramétrage SEO via '),
            ('https://yoast.com/enterprise/', 'Yoast', 'Optimisation SEO avec '),
            ('https://yoast.com/get-yoast-seo-premium-client/', 'Yoast', 'Optimisation SEO avec '),
            ('https://yoast.example/', 'Yoast', 'Optimisation SEO avec '),
            ('https://yoast.com/', 'Yoast', 'Optimisation SEO pour '),
        ]
        for target, anchor, prefix in cases:
            with self.subTest(target=target, anchor=anchor, prefix=prefix):
                html = f'<main><h1>Client Alpha</h1><p>{prefix}<a href="{target}">{anchor}</a>.</p></main>'
                data = self.extract(html, role='project', url='https://agency.example/project/client/')
                self.assertTrue(any(ref['url'] == target for ref in data['references']))

    def test_inline_label_criteria_is_documentation_and_preserves_real_project_target(self):
        target = 'https://www.enseignementsup-recherche.gouv.fr/fr/criteres-du-label-science-exemple-123?lang=fr#conditions'
        html = f'''<main><h1>Université Alpha</h1><p>Le site vitrine de l’Université présente
        les projets portés dans le cadre du label « <a href="{target}">Science Exemple</a> ».
        Les contenus sont regroupés dans un espace unique.</p>
        <a href="https://university.example/science/">Visiter le site</a></main>'''
        data = self.extract(html, role='project', url='https://agency.example/project/universite/')
        self.assertEqual([ref['url'] for ref in data['references']], ['https://university.example/science/'])
        proof = next(link for link in data['ignored_links'] if link['url'] == target)
        self.assertEqual(proof['reason'], 'label_criteria_citation')
        self.assertEqual(proof['href'], target)
        self.assertTrue(proof['locator'] and proof['context'])

    def test_label_criteria_rule_keeps_institution_clients_and_non_documentary_routes(self):
        root = 'https://www.enseignementsup-recherche.gouv.fr'
        cases = [(root + '/', 'Visiter le site', 'Création du site du ministère. '),
                 (root + '/fr/criteres-du-label-exemple-123', 'Visiter le site', 'Dans le cadre du label '),
                 (root + '/fr/criteres-du-label-exemple-123', 'Ministère Exemple', 'Création du site pour '),
                 (root + '/fr/labels-et-qualite', 'Science Exemple', 'Dans le cadre du label « '),
                 (root + '/fr/criteres-du-labelish', 'Science Exemple', 'Dans le cadre du label « ')]
        for target, anchor, prefix in cases:
            with self.subTest(target=target, anchor=anchor, prefix=prefix):
                html = f'<main><h1>Institution Alpha</h1><p>{prefix}<a href="{target}">{anchor}</a>.</p></main>'
                data = self.extract(html, role='project', url='https://agency.example/project/institution/')
                self.assertTrue(any(ref['url'] == target for ref in data['references']))

    def test_each_client_link_keeps_its_own_card_and_exact_url(self):
        html = '''<h1>Nos réalisations</h1>
        <article><h2>Maison Acme</h2><p>Création du site vitrine.</p>
          <a href="https://client.example/boutique?lang=fr#produits">Visiter le site</a></article>
        <article><h2>Studio Beta</h2><p>Référencement SEO.</p>
          <a href="https://beta.example/">Visiter le site</a></article>'''
        data = self.extract(html)
        self.assertEqual(len(data["references"]), 2)
        first, second = data["references"]
        self.assertEqual(first["url"], "https://client.example/boutique?lang=fr#produits")
        self.assertEqual(first["href"], first["url"])
        self.assertEqual(first["fetch_url"], "https://client.example/boutique?lang=fr")
        self.assertEqual(first["client_name"], "Maison Acme")
        self.assertEqual(first["relationship_kind"], "site_creation_claim")
        self.assertNotIn("Studio Beta", first["context"])
        self.assertEqual(second["relationship_kind"], "seo_claim")
        self.assertNotIn("maintenance_claim", second["relationship_kinds"])
        self.assertNotEqual(first["locator"], second["locator"])

    def test_generic_project_labels_and_decorated_ctas_are_not_client_names(self):
        for label in ("LE PROJET", "Le contexte", "Enjeux du projet", "Enjeux", "Voir le site ↗", "Voir en ligne"):
            with self.subTest(label=label):
                html = f'<title>Fiche de réalisation conservée</title><main><article><h1>{label}</h1><p>Création du site vitrine.</p><a href="https://client.example/offre?q=1#contact">Voir le site ↗</a></article></main>'
                data = self.extract(html, role="project", url="https://agency.example/realisations/client/")
                self.assertEqual(len(data["references"]), 1)
                ref = data["references"][0]
                self.assertIsNone(ref["client_name"])
                self.assertEqual(ref["project_title"], "Fiche de réalisation conservée")
                self.assertEqual(ref["state"], "candidate")
                self.assertEqual(ref["url"], "https://client.example/offre?q=1#contact")
                self.assertIn(label, ref["context"])

    def test_generic_heading_without_a_link_does_not_invent_an_unresolved_client(self):
        for label in ("LE PROJET", "Le contexte", "Enjeux", "Enjeux du projet"):
            with self.subTest(label=label):
                data = self.extract(f'<title>Présentation conservée</title><main><h1>{label}</h1><p>Notre travail est présenté ici.</p></main>', role="project", url="https://agency.example/realisations/client/")
                self.assertEqual(data["references"], [])
                self.assertEqual(data["title"], "Présentation conservée")
        data = self.extract('<article><h2>Le Projet Immobilier</h2><a href="https://client.example/">Voir le site</a></article>')
        self.assertEqual(data["references"][0]["client_name"], "Le Projet Immobilier")

    def test_store_creation_and_seo_are_both_claims_without_client_cms_inference(self):
        # Synthetic analogue of a flower-shop case, never a copied public page.
        html = '''<title>Fleuriste Exemple — Réalisation e-commerce</title><article><h1>LE PROJET</h1>
        <p>Une boutique en ligne développée sous WordPress et signée notre studio.</p>
        <h2>Notre expertise</h2><ul><li>RÉFÉRENCEMENT</li><li>PAIEMENT SÉCURISÉ</li></ul>
        <a href="http://fleuriste.example/">Voir le site</a></article>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/fleuriste/")
        ref = data["references"][0]
        self.assertIsNone(ref["client_name"])
        self.assertEqual(ref["relationship_kinds"], ["ecommerce_creation_claim", "seo_claim"])
        self.assertEqual(ref["relationship_kind"], "ecommerce_creation_claim")
        self.assertEqual(ref["project_title"], "Fleuriste Exemple — Réalisation e-commerce")
        self.assertEqual(ref["state"], "candidate")
        self.assertNotIn("cms", ref)
        self.assertNotIn("cms", data)
        self.assertEqual(self.extract(html, role="client", url="https://fleuriste.example/")["wordpress_evidence"], [])

    def test_intranet_ux_redesign_does_not_claim_creation_of_the_linked_public_site(self):
        html = '''<title>Design de l'intranet Industrie Exemple</title><section><h2>Le contexte</h2>
        <p>Designer et consultant web UX, l'entreprise m'a contacté pour le conseil et la proposition d'un nouveau design pour l'outil intranet.</p>
        <p>L'enjeu de cette refonte portait sur l'optimisation ergonomique et fonctionnelle de ce site intranet.</p>
        <a href="https://industrie.example/">Voir en ligne</a></section>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/intranet-industrie/")
        ref = data["references"][0]
        self.assertIsNone(ref["client_name"])
        self.assertEqual(ref["url"], "https://industrie.example/")
        self.assertEqual(ref["relationship_kinds"], ["intranet_design_claim"])
        self.assertEqual(ref["relationship_kind"], "intranet_design_claim")
        self.assertEqual(ref["state"], "candidate")

    def test_configurator_visit_preserves_component_scope_without_inventing_development(self):
        html = '''<main><h1>Entreprise Exemple — Configurateur produit</h1><section><h2>Enjeux du projet</h2>
        <h3>Configurateur produit</h3><p>Icônes sur-mesure</p>
        <a href="https://client.example/configurateur/">Voir le configurateur</a></section></main>'''
        ref = self.extract(html, role="project", url="https://agency.example/projets/configurateur/")["references"][0]
        self.assertEqual(ref["relationship_kinds"], ["configurator_claim"])
        self.assertEqual(ref["url"], "https://client.example/configurateur/")
        self.assertEqual(ref["project_title"], "Entreprise Exemple — Configurateur produit")
        self.assertNotIn("site_creation_claim", ref["relationship_kinds"])

    def test_explicit_component_development_and_design_keep_both_scoped_claims(self):
        for component, prefix in (("intranet", "intranet"), ("configurateur produit", "configurator")):
            with self.subTest(component=component):
                html = f'<article><h2>Acme</h2><p>Design UX et développement du {component}.</p><a href="https://client.example/">Voir le site</a></article>'
                ref = self.extract(html)["references"][0]
                self.assertEqual(ref["relationship_kinds"], [prefix + "_design_claim", prefix + "_creation_claim"])
                self.assertNotIn("site_creation_claim", ref["relationship_kinds"])

    def test_distinct_public_creation_and_intranet_design_do_not_erase_each_other(self):
        html = '<article><h2>Acme</h2><p>Design UX de son intranet. Création du site public. Référencement SEO.</p><a href="https://client.example/">Voir le site</a></article>'
        ref = self.extract(html)["references"][0]
        self.assertEqual(ref["relationship_kinds"], ["intranet_design_claim", "site_creation_claim", "seo_claim"])

    def test_physical_shop_and_visual_identity_do_not_imply_an_online_store(self):
        html = '<article><h2>Fleuriste Acme</h2><p>Création de son identité visuelle pour la boutique du centre-ville.</p><a href="https://client.example/">Voir le site</a></article>'
        self.assertEqual(self.extract(html)["references"][0]["relationship_kinds"], ["portfolio_claim"])

    def test_review_search_and_profile_links_are_resources_with_exact_evidence(self):
        urls = ["https://www.google.com/search?q=agence#lrd=place,1,,,", "https://google.fr/search?q=agence&lrd=place",
                "https://www.sortlist.fr/agency/agency-example", "https://www.sortlist.com/fr/agency/agency-example",
                "https://fr.trustpilot.com/review/agency.example"]
        html = '<h1>Nos références</h1><section><h2>Nos Clients Témoignent</h2><p>Retrouvez les avis de nos clients.</p>'
        html += ''.join(f'<a href="{url}">Avis de notre agence</a>' for url in urls)
        html += '</section><article><h2>Maison Acme</h2><a href="https://client.example/">Visiter le site</a></article>'
        data = self.extract(html)
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://client.example/"])
        resources = [link for link in data["ignored_links"] if link["reason"] in {"review_search_resource", "review_profile_resource"}]
        self.assertEqual({link["url"] for link in resources}, set(urls))
        self.assertTrue(all(link["href"] == link["url"] and link["locator"] and "avis" in link["context"].lower() for link in resources))

    def test_sharing_actions_do_not_become_ambiguous_client_references(self):
        urls = ["https://www.addtoany.com/add_to/" + name + "?linkurl=https%3A%2F%2Fagency.example%2Freferences%2F"
                for name in ("facebook", "twitter", "google_plus", "linkedin")]
        html = '<main><article><h1>Nos références</h1><p>Les entreprises qui nous font confiance.</p><div>'
        html += ''.join(f'<a href="{url}"><span class="icon"></span></a>' for url in urls) + '</div></article></main>'
        data = self.extract(html)
        self.assertEqual(data["references"], [])
        resources = [link for link in data["ignored_links"] if link["reason"] == "sharing_resource"]
        self.assertEqual({link["href"] for link in resources}, set(urls))
        self.assertTrue(all(link["locator"] and link["context"] for link in resources))

    def test_review_and_share_companies_are_not_blacklisted_by_brand(self):
        urls = ("https://www.google.com/", "https://www.sortlist.fr/", "https://www.trustpilot.com/", "https://www.addtoany.com/",
                "https://www.php.net/", "https://www.helloasso.com/", "https://www.francenum.gouv.fr/")
        html = '<h1>Nos réalisations</h1>' + ''.join(f'<article><h2>Client {i}</h2><p>Création du site internet.</p><a href="{url}">Visiter le site</a></article>' for i, url in enumerate(urls))
        data = self.extract(html)
        self.assertEqual({ref["url"] for ref in data["references"]}, set(urls))
        self.assertTrue(all(ref["state"] == "candidate" for ref in data["references"]))
        lookalikes = ('https://sortlist.fr.example/agency/agency-example', 'https://google.com.example/search?q=a#lrd=place',
                      'https://www.sortlist.fr/agency-tools/', 'https://www.google.com/search?q=ordinary')
        for url in lookalikes:
            with self.subTest(url=url):
                ref = self.extract(f'<article><h2>Maison Acme</h2><a href="{url}">Voir le site</a></article>')["references"][0]
                self.assertEqual(ref["url"], url)

    def test_long_linked_card_name_needs_local_label_and_concordant_logo(self):
        description = "Une entreprise locale qui présente ses produits et ses engagements à ses clients. " * 4
        html = '<h1>Nos références</h1><div class="card"><a href="https://client.example/">'
        html += '<div class="picture"><div class="logo"><img src="/logo.png" alt="Maison Acme"></div></div>'
        html += '<div class="content"><div class="card-name"><p>Maison Acme</p></div><div class="card-category">Site vitrine</div>'
        html += '<div class="card-description">' + description + '</div></div></a></div>'
        data = self.extract(html)
        self.assertEqual(len(data["references"]), 1)
        ref = data["references"][0]
        self.assertEqual(ref["client_name"], "Maison Acme")
        self.assertEqual(ref["state"], "candidate")
        self.assertEqual(ref["relationship_kinds"], ["portfolio_claim"])
        self.assertIn(description[:100], ref["context"])
        inconsistent = self.extract(html.replace('alt="Maison Acme"', 'alt="Autre société"'))["references"][0]
        self.assertEqual(inconsistent["state"], "ambiguous")
        no_label = self.extract(html.replace('class="card-name"', 'class="text"'))["references"][0]
        self.assertEqual(no_label["state"], "ambiguous")

    def test_savoir_faire_inside_a_description_is_not_a_visit_cta(self):
        html = '<article><h2>Maison Acme</h2><a href="https://unclear.example/">Notre savoir-faire accompagne les entreprises depuis longtemps.</a></article>'
        ref = self.extract(html)["references"][0]
        self.assertEqual(ref["state"], "ambiguous")

    def test_release_note_and_explicit_platform_recommendation_are_not_clients(self):
        html = '''<main><h1>Association Acme</h1><p>Maintenance du site WordPress de notre client.</p>
        <p><a href="https://client.example/">Voir le site</a></p><p><a href="https://www.php.net/releases/8.0/fr.php">Plus d'info sur PHP8</a></p>
        <p>En effet la plateforme <a href="https://www.helloasso.com/">helloasso est dédiée aux associations</a> ! Très pratique ! Consultez l <a href="https://www.helloasso.com/associations">eurs services pour votre association</a> !</p></main>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/association/")
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://client.example/"])
        ignored = {link["url"]: link for link in data["ignored_links"]}
        self.assertEqual(ignored["https://www.php.net/releases/8.0/fr.php"]["reason"], "technical_release_resource")
        self.assertEqual(ignored["https://www.helloasso.com/"]["reason"], "platform_recommendation_citation")
        self.assertEqual(ignored["https://www.helloasso.com/associations"]["reason"], "platform_recommendation_citation")
        self.assertTrue(all(link["locator"] and link["context"] for link in ignored.values()))

    def test_publisher_france_num_profile_is_not_the_client_of_a_project(self):
        html = '''<main><h1>Maintenance du site Maison Acme</h1><p><a href="https://client.example/">Voir le site</a></p>
        <a href="https://www.francenum.gouv.fr/activateurs/studio-exemple">Alex Exemple — Activateur France Numérique</a></main>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://client.example/"])
        proof = next(link for link in data["ignored_links"] if link["reason"] == "professional_profile_resource")
        self.assertEqual(proof["href"], "https://www.francenum.gouv.fr/activateurs/studio-exemple")
        self.assertIn("Activateur", proof["context"])

    def test_intranet_redesign_scope_does_not_depend_on_sentence_order(self):
        html = '<article><h2>Acme</h2><p>Refonte du site intranet. Un nouveau design UX de cet outil intranet.</p><a href="https://client.example/">Voir le site</a></article>'
        self.assertEqual(self.extract(html)["references"][0]["relationship_kinds"], ["intranet_design_claim"])

    def test_footer_vendor_social_and_demo_never_become_client_references(self):
        html = '''<h1>Nos réalisations</h1>
        <article><h2>Maison Acme</h2><a href="https://acme.example/">Voir le site</a></article>
        <section><h2>Nos partenaires</h2><a href="https://vendor.example/">Fournisseur</a></section>
        <a href="https://instagram.com/agency">Instagram</a>
        <article><h2>Démo thème</h2><a href="https://demo.example/theme/">Voir la démo</a></article>
        <footer><a href="https://host.example/">Notre hébergeur</a></footer>'''
        data = self.extract(html)
        targets = [ref["url"] for ref in data["references"] if ref["url"]]
        self.assertEqual(targets, ["https://acme.example/"])
        reasons = {link["reason"] for link in data["ignored_links"]}
        self.assertTrue({"vendor_or_partner", "navigation_or_footer", "social_or_platform_resource", "demo_or_preview"}.issubset(reasons))

    def test_client_on_wordpress_com_is_preserved(self):
        data = self.extract('<article><h2>Maison Acme</h2><a href="https://maisonacme.wordpress.com/contact/">Voir le site</a></article>')
        self.assertEqual(data["references"][0]["url"], "https://maisonacme.wordpress.com/contact/")

    def test_wordpress_assets_and_generator_are_not_service_evidence(self):
        html = '<meta name="generator" content="WordPress 6.9"><script src="/wp-includes/a.js"></script><h1>Agence créative à Lyon</h1>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(data["wordpress_evidence"], [])

    def test_service_offer_does_not_require_wordpress_for_the_agency_site(self):
        html = '<meta name="generator" content="Other CMS"><h1>Agence numérique</h1><p>Nous proposons la création et la maintenance de sites WordPress.</p>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(len(data["wordpress_evidence"]), 1)
        self.assertEqual(data["wordpress_evidence"][0]["kind"], "service_offer_claim")
        self.assertIn("maintenance", data["wordpress_evidence"][0]["excerpt"])

    def test_blog_wordpress_mentions_are_not_an_agency_offer(self):
        data = self.extract('<h1>Comment créer un site WordPress</h1><p>La création WordPress expliquée.</p>', role="agency", url="https://agency.example/blog/guide-wordpress/")
        self.assertEqual(data["wordpress_evidence"], [])

    def test_client_wordpress_cannot_qualify_agency_service(self):
        data = self.extract('<h1>Agence WordPress</h1><p>Nous réalisons des créations WordPress.</p>', role="client", url="https://client.example/")
        self.assertEqual(data["wordpress_evidence"], [])
        self.assertEqual(data["location_evidence"], [])
        self.assertEqual(data["references"], [])

    def test_search_city_and_service_area_are_not_an_address(self):
        data = self.extract('<h1>Agence WordPress Lyon</h1><p>Nous intervenons à Lyon et Grenoble.</p>', role="agency", url="https://agency.example/lyon/")
        kinds = {e["kind"] for e in data["location_evidence"]}
        self.assertEqual(kinds, {"ambiguous", "service_area"})

    def test_postal_address_is_separate_geographic_evidence(self):
        data = self.extract('<h1>Notre agence</h1><address>12 rue des Érables, 69002 Lyon</address>', role="agency", url="https://agency.example/contact/")
        self.assertEqual(data["location_evidence"][0]["kind"], "address")
        self.assertIn("69002 Lyon", data["location_evidence"][0]["excerpt"])

    def test_unlinked_project_name_stays_unresolved_without_invented_domain(self):
        data = self.extract('<article><h2>Maison Acme</h2><p>Identité visuelle.</p><img alt="Logo Maison Acme" src="/acme.png"></article>')
        self.assertEqual(len(data["references"]), 1)
        ref = data["references"][0]
        self.assertIsNone(ref["url"])
        self.assertEqual(ref["client_name"], "Maison Acme")
        self.assertEqual(ref["state"], "unresolved")
        self.assertEqual(ref["relationship_kind"], "portfolio_claim")

    def test_project_card_without_outgoing_site_keeps_internal_project_url(self):
        data = self.extract('<div class="project-card"><h2>Maison Acme</h2><a href="/realisations/maison-acme/">Découvrir le projet</a></div>')
        self.assertEqual(data["internal_links"][0]["role"], "project")
        self.assertIsNone(data["references"][0]["url"])
        self.assertEqual(data["references"][0]["project_url"], "https://agency.example/realisations/maison-acme/")

    def test_homepage_portfolio_section_is_distinct_from_other_external_links(self):
        html = '''<h1>Agence de création</h1><p><a href="https://tool.example/">Outil de productivité</a></p>
        <section id="realisations"><h2>Nos réalisations</h2><div class="card"><h3>Maison Acme</h3><a href="https://acme.example/">Voir le site</a></div></section>'''
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual([r["url"] for r in data["references"]], ["https://acme.example/"])

    def test_context_keeps_explicit_service_date_without_copyright_guess(self):
        data = self.extract('<article><h2>Maison Acme</h2><p>Maintenance WordPress.</p><time datetime="2023-04">Avril 2023</time><a href="https://acme.example/">Voir le site</a></article><footer>© 2026</footer>')
        ref = data["references"][0]
        self.assertEqual(ref["relationship_kind"], "maintenance_claim")
        self.assertEqual(ref["service_date"], "2023-04")
        without_date = self.extract('<article><h2>Acme</h2><a href="https://acme.example/">Voir le site</a></article><footer>© 2026</footer>')
        self.assertIsNone(without_date["references"][0]["service_date"])

    def test_multiple_links_same_target_keep_distinct_link_evidence(self):
        data = self.extract('<article><h2>Acme</h2><a href="https://acme.example/a">Voir le site</a><a href="https://acme.example/b">Voir la boutique</a></article>')
        self.assertEqual(len(data["references"]), 2)
        self.assertNotEqual(data["references"][0]["locator"], data["references"][1]["locator"])

    def test_logo_name_in_clients_section_has_no_inferred_domain(self):
        data = self.extract('<section class="nos-clients"><h2>Nos clients</h2><img alt="Logo Maison Acme" src="/acme.png"></section>', role="agency", url="https://agency.example/")
        self.assertEqual(data["references"][0]["client_name"], "Maison Acme")
        self.assertIsNone(data["references"][0]["url"])

    def test_nested_card_does_not_duplicate_a_resolved_reference(self):
        data = self.extract('<article><div class="project-details"><h2>Maison Acme</h2><a href="https://acme.example/">Voir le site</a></div></article>')
        self.assertEqual(len(data["references"]), 1)
        self.assertEqual(data["references"][0]["url"], "https://acme.example/")

    def test_project_page_reads_explicit_service_but_generic_source_stays_ambiguous(self):
        data = self.extract('<main><h1>Maison Acme</h1><p>Création du site internet.</p><p><a href="https://acme.example/">Visiter le site</a></p><p>Documentation : <a href="https://source.example/">Source technique</a></p></main>', role="project", url="https://agency.example/realisations/maison-acme/")
        client, source = data["references"]
        self.assertEqual(client["relationship_kind"], "site_creation_claim")
        self.assertEqual(client["state"], "candidate")
        self.assertEqual(source["state"], "ambiguous")

    def test_project_client_address_does_not_locate_the_agency(self):
        data = self.extract('<h1>Client lyonnais</h1><p>Son établissement : 20 rue des Lilas, 69003 Lyon.</p>', role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual(data["location_evidence"], [])
        data = self.extract('<h1>Nos réalisations</h1><article><h2>Maison Acme</h2><address>20 rue des Lilas, 69003 Lyon</address></article>')
        self.assertEqual(data["location_evidence"], [])

    def test_homepage_client_address_does_not_locate_the_agency(self):
        html = '<h1>Agence de Paris</h1><section id="references"><article><h3>Notre client lyonnais</h3><address>12 rue Exemple, 69000 Lyon</address><a href="https://client.example/">Voir le site</a></article></section>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(data["location_evidence"], [])
        # The reference itself remains available; only its geographic subject differs.
        self.assertEqual(data["references"][0]["url"], "https://client.example/")

    def test_unlabelled_card_in_homepage_reference_section_keeps_geographic_subject(self):
        html = '<h1>Agence parisienne</h1><section><h2>Nos références</h2><div><h3>Acme</h3><p>12 rue Exemple, 69002 Lyon</p></div></section><footer><address>3 rue Agence, 69003 Lyon</address></footer>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(len(data["location_evidence"]), 1)
        self.assertIn("3 rue Agence", data["location_evidence"][0]["excerpt"])

    def test_client_business_wordpress_offer_is_not_the_publisher_offer(self):
        html = '<h1>Agence de communication</h1><section id="references"><article><h3>Notre client : une agence WordPress</h3><p>Notre client propose des services WordPress.</p><a href="https://client.example/">Voir le site</a></article></section>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(data["wordpress_evidence"], [])

    def test_explicit_wordpress_project_service_retains_its_distinct_scope(self):
        html = '<h1>Agence créative</h1><section id="references"><article><h3>Acme</h3><p>Refonte du site WordPress.</p><a href="https://client.example/">Voir le site</a></article></section>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual(len(data["wordpress_evidence"]), 1)
        self.assertEqual(data["wordpress_evidence"][0]["kind"], "project_service_claim")

    def test_contact_link_with_word_project_remains_a_qualification_page(self):
        data = self.extract('<nav><a href="/contact/">Parlons de votre projet</a></nav>', role="agency", url="https://agency.example/")
        self.assertEqual(data["internal_links"][0]["role"], "qualification")

    def test_map_in_project_contact_section_is_not_a_client(self):
        html = '<h1>Contact</h1><section id="project-contact"><h2>Coordonnées</h2><a href="https://maps.app.goo.gl/fixture">Voir sur Google Maps</a></section>'
        data = self.extract(html, role="agency", url="https://agency.example/contact/")
        self.assertEqual(data["inferred_role"], "agency")
        self.assertEqual(data["references"], [])
        self.assertIn("social_or_platform_resource", [item["reason"] for item in data["ignored_links"]])

    def test_editorial_project_slug_and_portfolio_advice_do_not_attribute_a_client(self):
        html = '<article><h1>Comment choisir une agence pour votre projet web</h1><h3>L’expertise et le portfolio</h3><p>Choisissez <a href="https://provider.example/">Agence WordPress Lyon</a> pour la création de votre site WordPress.</p></article>'
        data = self.extract(html, role="agency", url="https://magazine.example/comment-choisir-une-agence-pour-votre-projet-web/")
        self.assertEqual(data["references"], [])
        self.assertEqual(data["wordpress_evidence"], [])
        self.assertEqual(data["location_evidence"], [])
        self.assertTrue(data["coverage"]["editorial_context"])
        self.assertIn("editorial_citation", [item["reason"] for item in data["ignored_links"]])

    def test_advice_headings_are_not_unresolved_client_names(self):
        html = '<article><h1>Meilleur freelance web à Lyon</h1><section><h2>1. Portfolio et réalisations</h2><div class="card"><h3>Vérifiez le portfolio en détail</h3><p>Regardez les sites récents.</p></div><div class="card"><h3>Demandez des références clients à Lyon</h3></div></section></article>'
        data = self.extract(html, role="agency", url="https://magazine.example/meilleur-freelance-web/lyon/")
        self.assertEqual(data["references"], [])

    def test_seo_slug_and_article_words_do_not_become_portfolio_navigation(self):
        html = '<h1>Agence créative</h1><nav><a href="/referencement-seo-lyon/">Référencement SEO</a><a href="/comment-optimiser-son-site-wordpress/">Optimiser WordPress</a><a href="/portfolio/">Nos réalisations</a></nav>'
        data = self.extract(html, role="agency", url="https://agency.example/")
        self.assertEqual([(item["url"], item["role"]) for item in data["internal_links"]], [("https://agency.example/portfolio/", "portfolio")])
        seo = self.extract('<h1>Référencement SEO à Lyon</h1><p>Nos conseils pour votre projet web.</p><a href="https://tool.example/">Outil</a>', role="portfolio", url="https://agency.example/referencement-seo-lyon/")
        self.assertEqual(seo["inferred_role"], "agency")
        self.assertEqual(seo["references"], [])

    def test_one_nested_portfolio_advice_heading_does_not_label_the_whole_article(self):
        html = '<article><h1>Choisir son prestataire</h1><section><h3>Portfolio</h3><p>Voici un <a href="https://provider.example/">prestataire</a>.</p></section></article>'
        data = self.extract(html, role="project", url="https://magazine.example/choisir-son-prestataire/")
        self.assertEqual(data["references"], [])
        self.assertEqual(data["wordpress_evidence"], [])

    def test_numbered_agency_directory_does_not_qualify_publisher_from_profiles(self):
        html = '<h1>Les 40 meilleurs Agences Web à Lyon</h1><article><h2>Studio Acme</h2><p>Nous sommes une agence de création WordPress à Lyon.</p><address>12 rue Client, 69003 Lyon</address></article>'
        data = self.extract(html, role="agency", url="https://directory.example/lyon-agence-web/")
        self.assertTrue(data["coverage"]["editorial_context"])
        self.assertEqual(data["wordpress_evidence"], [])
        self.assertEqual(data["location_evidence"], [])
        self.assertEqual(data["references"], [])

    def test_award_link_is_a_resource_and_actual_project_site_remains_candidate(self):
        html = '<main><h1>Maison Acme</h1><p><a href="https://acme.example/">Visiter le site</a></p><section><h2>Projet primé</h2><ul><li>CSS Design Awards Site of the Day <a href="https://www.cssdesignawards.com/sites/acme/12345/">Voir le détail</a></li></ul></section></main>'
        data = self.extract(html, role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual([item["url"] for item in data["references"] if item["url"]], ["https://acme.example/"])
        self.assertEqual(data["references"][0]["state"], "candidate")
        self.assertIn("award_resource", [item["reason"] for item in data["ignored_links"]])

    def test_founder_malt_profile_is_not_a_client_but_platform_corporate_can_be(self):
        html = '<h1>Nos réalisations</h1><article><h2>Malt</h2><p>Création de leur site web.</p><a href="https://www.malt.fr/">Visiter le site</a></article><section class="expert-grid"><h2>Notre équipe</h2><p>Alex Martin, fondateur</p><a href="https://www.malt.fr/profile/alexfixture">Voir profil Malt</a></section>'
        data = self.extract(html)
        self.assertEqual([item["url"] for item in data["references"] if item["url"]], ["https://www.malt.fr/"])
        self.assertIn("professional_profile_resource", [item["reason"] for item in data["ignored_links"]])

    def test_contact_cta_team_and_form_do_not_create_unresolved_client_names(self):
        html = '<h1>Nos références</h1><div class="cta-card"><h2>Besoin d’aide ?</h2><p>Notre équipe répond sous 24h.</p></div><article class="team-card"><h2>Alex Martin, fondateur</h2></article><form><article><h2>Votre projet web</h2><input name="company"></article></form><article><h2>Maison Acme</h2><p>Identité visuelle pour notre client.</p></article>'
        data = self.extract(html)
        self.assertEqual([item["client_name"] for item in data["references"]], ["Maison Acme"])

    def test_industrial_maintenance_is_not_a_web_maintenance_claim(self):
        html = '<article><h2>Industrie Acme</h2><p>Ses filtres équipent des chaînes de maintenance lourdes et des équipes de maintenance industrielle. Le site web présente le catalogue.</p><a href="https://industrial.example/">Visiter le site</a></article>'
        data = self.extract(html)
        self.assertNotIn("maintenance_claim", data["references"][0]["relationship_kinds"])
        web = self.extract('<article><h2>Maison Acme</h2><p>Contrat de maintenance du site WordPress.</p><a href="https://acme.example/">Voir le site</a></article>')
        self.assertIn("maintenance_claim", web["references"][0]["relationship_kinds"])

    def test_showcase_presentation_keeps_urls_but_leaves_commercial_relation_unknown(self):
        html = '<h1>Nos réalisations WordPress</h1><section><h2>Maison Acme</h2><p>Refonte de leur site web.</p><a href="https://acme.example/">Voir le site</a></section><section><h2>Notre approche, secteur par secteur</h2><p>Des sites conçus par notre équipe pour montrer notre approche.</p><div><h3>Studio Beta</h3><figure><img alt="Studio Beta sur ordinateur" src="a.png"></figure><figure><img alt="Studio Beta sur mobile" src="b.png"></figure><ul><li>Design éditorial</li><li>Navigation orientée achat</li></ul><a href="https://beta.example/">Voir le site Studio Beta</a></div></section>'
        data = self.extract(html, role="portfolio", url="https://agency.example/portfolio/")
        targets = {item["url"]: item for item in data["references"] if item["url"]}
        self.assertEqual(targets["https://acme.example/"]["client_name"], "Maison Acme")
        self.assertEqual(targets["https://acme.example/"]["state"], "candidate")
        self.assertEqual(targets["https://beta.example/"]["client_name"], "Studio Beta")
        self.assertEqual(targets["https://beta.example/"]["state"], "ambiguous")
        self.assertEqual(targets["https://beta.example/"]["relationship_kind"], "showcase_claim")
        self.assertEqual(targets["https://beta.example/"]["commercial_relationship"], "unknown")
        self.assertNotIn("fictif", str(targets["https://beta.example/"]))

    def test_explicit_fictional_demo_disclosure_qualifies_its_four_linked_models(self):
        targets = ['https://electrician.agency.example/', 'https://plumber.example/',
                   'https://locksmith.example/', 'https://garage.example/']
        disclosure = 'Ces sites de démonstration présentent des entreprises fictives. Votre site sera personnalisé.'
        html = '<h1>Nos réalisations</h1><section><div><div><h2>Modèles par métier</h2>'
        html += f'<p>{disclosure}</p></div><div class="grid">'
        html += ''.join(f'<article><h3>Modèle métier {i}</h3><a href="{url}">Voir le modèle</a></article>'
                        for i, url in enumerate(targets))
        html += '</div></div></section>'
        data = self.extract(html)
        refs = [ref for ref in data['references'] if ref.get('url')]
        self.assertEqual([ref['url'] for ref in refs], targets)
        for ref in refs:
            self.assertEqual(ref['href'], ref['url'])
            self.assertEqual(ref['state'], 'ambiguous')
            self.assertEqual(ref['relationship_kind'], 'showcase_claim')
            self.assertEqual(ref['commercial_relationship'], 'unknown')
            self.assertEqual(ref['presentation_reason'], 'explicit_fictional_demo')
            self.assertEqual(ref['presentation_evidence'], disclosure)
            self.assertTrue(ref['presentation_locator'].endswith('/p[1]'))
            self.assertTrue(ref['context'] and ref['locator'])
        self.assertFalse(any(item['url'] in targets for item in data['ignored_links']))

    def test_fictional_demo_section_does_not_downgrade_real_client_next_to_it(self):
        html = '''<h1>Nos réalisations</h1><section><h2>Les sites des clients</h2>
        <article><h3>Couverture Alpha</h3><p>Refonte complète du site de notre client.</p>
        <a href="https://alpha.example/">Voir le site</a></article></section>
        <section><div><h2>Nos modèles</h2><p>Ces sites de démonstration présentent des entreprises fictives.</p>
        <article><h3>Plombier</h3><a href="https://plumber.example/">Voir le modèle</a></article></div></section>'''
        refs = {ref['url']: ref for ref in self.extract(html)['references'] if ref.get('url')}
        self.assertEqual(refs['https://alpha.example/']['state'], 'candidate')
        self.assertEqual(refs['https://alpha.example/']['relationship_kind'], 'site_creation_claim')
        self.assertNotIn('presentation_reason', refs['https://alpha.example/'])
        self.assertEqual(refs['https://plumber.example/']['state'], 'ambiguous')

    def test_model_or_demo_prose_alone_does_not_declare_a_fictional_business(self):
        texts = ['Nos modèles par métier.', 'Une démonstration des fonctionnalités du site de notre client.',
                 'Ces entreprises fictives illustrent une étude de cas.',
                 'Ces sites de démonstration présentent nos entreprises clientes.']
        for prose in texts:
            with self.subTest(prose=prose):
                html = f'''<h1>Nos réalisations</h1><section><h2>Nos modèles</h2><p>{prose}</p>
                <article><h3>Maison Alpha</h3><a href="https://alpha.example/">Voir le site</a></article></section>'''
                ref = next(x for x in self.extract(html)['references'] if x.get('url'))
                self.assertEqual(ref['state'], 'candidate')
                self.assertNotIn('presentation_reason', ref)

    def test_disclosure_in_another_card_or_nested_section_is_not_borrowed(self):
        disclosure = '<p>Ces sites de démonstration présentent des entreprises fictives.</p>'
        for wrapper in ('article', 'section', 'div class="card"'):
            with self.subTest(wrapper=wrapper):
                tag = wrapper.split()[0]
                html = f'''<h1>Nos réalisations</h1><section><h2>Nos projets</h2>
                <{wrapper}><h3>Présentation à part</h3>{disclosure}</{tag}>
                <article><h3>Client Alpha</h3><a href="https://alpha.example/">Voir le site</a></article></section>'''
                ref = next(x for x in self.extract(html)['references'] if x.get('url'))
                self.assertEqual(ref['state'], 'candidate')
                self.assertNotIn('presentation_reason', ref)

    def test_hidden_or_quoted_fictional_disclosure_does_not_qualify_a_client(self):
        disclosure = '<p>Ces sites de démonstration présentent des entreprises fictives.</p>'
        for quote in (f'<div hidden>{disclosure}</div>', f'<blockquote>{disclosure}</blockquote>',
                      f'<pre>{disclosure}</pre>'):
            with self.subTest(quote=quote):
                html = f'''<h1>Nos réalisations</h1><section><h2>Nos projets</h2>{quote}
                <article><h3>Client Alpha</h3><a href="https://alpha.example/">Voir le site</a></article></section>'''
                ref = next(x for x in self.extract(html)['references'] if x.get('url'))
                self.assertEqual(ref['state'], 'candidate')
                self.assertNotIn('presentation_reason', ref)

    def test_fictional_demo_presentation_retains_scoped_claim_and_profile_evidence(self):
        html = '''<h1>Nos réalisations</h1><section><p>Ces sites de démonstration présentent des entreprises fictives.</p>
        <article><h3>Projet Alpha</h3><p>Client: Alpha</p><p>Online: client.example</p>
        <p>Création du site internet.</p><a href="https://naapo.net/user/fixture">View Website</a></article></section>'''
        ref = next(x for x in self.extract(html)['references'] if x.get('url'))
        self.assertEqual(ref['state'], 'ambiguous')
        self.assertEqual(ref['presentation_reason'], 'explicit_fictional_demo')
        self.assertEqual(ref['attribution_limit'], 'third_party_profile_online_mismatch')
        self.assertEqual(ref['target_kind'], 'third_party_profile')
        self.assertEqual(ref['relationship_kinds'], ['showcase_claim', 'site_creation_claim'])
        self.assertEqual(ref['attribution_evidence']['declared_host'], 'client.example')

    def test_limits_and_javascript_suspicion_are_observations(self):
        data = self.extract('<noscript>Veuillez activer JavaScript</noscript><script src="a"></script><script src="b"></script><script src="c"></script>')
        self.assertTrue(data["coverage"]["javascript_suspected"])
        self.assertFalse(data["coverage"]["rendered"])
        data = self.extract('<div>' * 100)
        self.assertIn("depth", data["coverage"]["limits_reached"])

    def test_linked_visual_cards_keep_local_names_instead_of_section_heading(self):
        html = '''<h1>Nos références</h1><section><h2>Des sites que nous avons créés</h2>
        <div class="slider"><a class="proj" href="https://acme.example/">
        <span><img alt="Site Maison Acme"></span><span><b>Maison Acme</b><span>Restaurant · Paris</span></span></a>
        <a href="https://beta.example/"><img alt="Site Studio Beta"><strong>Studio Beta</strong><span>Éditeur · Lille</span></a></div></section>'''
        refs = self.extract(html)["references"]
        self.assertEqual([(r["client_name"], r["state"]) for r in refs], [("Maison Acme", "candidate"), ("Studio Beta", "candidate")])
        self.assertNotIn("Studio Beta", refs[0]["context"])
        self.assertEqual(refs[0]["relationship_kind"], "portfolio_claim")

    def test_explicit_case_study_under_news_path_is_followed_but_blog_advice_is_not(self):
        html = '''<h1>Nos références</h1><a href="/actualites/clients/case-study/maison-acme/">
        <img alt="Site Maison Acme"><b>Maison Acme</b></a>
        <a href="/actualites/conseils/choisir-son-site/">Choisir son site</a>'''
        data = self.extract(html)
        self.assertEqual([(r["url"], r["role"]) for r in data["internal_links"]], [("https://agency.example/actualites/clients/case-study/maison-acme/", "project")])
        ref = data["references"][0]
        self.assertEqual(ref["client_name"], "Maison Acme")
        self.assertIsNone(ref["url"])
        self.assertEqual(ref["project_url"], data["internal_links"][0]["url"])
        case = self.extract('<main><h1>Maison Acme</h1><p>Création du site WordPress.</p><a href="https://acme.example/">Voir le site</a></main>', role="project", url=data["internal_links"][0]["url"])
        self.assertFalse(case["coverage"]["editorial_context"])
        self.assertEqual(case["references"][0]["url"], "https://acme.example/")
        self.assertEqual(case["wordpress_evidence"][0]["kind"], "project_service_claim")

    def test_accessible_case_card_keeps_name_and_project_without_inventing_site(self):
        html = '<h1>Nos réalisations</h1><a href="/realisations/acme/" aria-label="Maison Acme"><div style="background-image:url(/acme.jpg)"></div><span>Tourisme</span><span>// VOIR LE CAS</span></a>'
        refs = self.extract(html)["references"]
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["client_name"], "Maison Acme")
        self.assertEqual(refs[0]["state"], "unresolved")
        self.assertEqual(refs[0]["project_url"], "https://agency.example/realisations/acme/")

    def test_domain_anchor_in_named_reference_card_is_a_site_candidate(self):
        data = self.extract('<div class="card"><h2>Maison Acme</h2><p>Nous avons créé son site <a href="https://www.acme.example/">acme.example</a>.</p></div>')
        self.assertEqual(data["references"][0]["client_name"], "Maison Acme")
        self.assertEqual(data["references"][0]["state"], "candidate")

    def test_project_narrative_and_screenshots_are_not_extra_client_names(self):
        html = '''<main><h1>Maison Acme</h1><a href="https://acme.example/">Visiter le site</a>
        <article><div>// CONTEXTE</div><h2>Une industrie exigeante</h2><p>Le marché du client.</p></article>
        <article><div>// SOLUTION</div><h2>WordPress sur mesure</h2><p>Refonte du site WordPress.</p></article>
        <figure><img alt="Maison Acme sur ordinateur"></figure></main>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual([(r["url"], r["client_name"]) for r in data["references"]], [("https://acme.example/", "Maison Acme")])
        data = self.extract('<h1>Nos références</h1><article><div>// INDEX</div><h2>Ce que ces cas racontent</h2></article><figure><img alt="Logo Studio Beta"></figure>')
        self.assertEqual([r["client_name"] for r in data["references"]], ["Studio Beta"])

    def test_audit_service_navigation_is_qualification_and_not_a_project(self):
        data = self.extract('<h1>Nos références</h1><section><h2>Nos services</h2><a href="/audit-seo-gratuit/">Recevoir un audit</a></section>')
        self.assertEqual(data["internal_links"][0]["role"], "qualification")

    def test_explicit_created_sites_section_on_service_page_keeps_only_its_cards(self):
        html = '<h1>Audit SEO</h1><div class="form-card"><h2>Recevoir un audit gratuit</h2></div><section><h2>Des sites que nous avons créés</h2><a href="https://acme.example/"><img alt="Site Maison Acme"><b>Maison Acme</b></a></section><figure><img alt="Portrait de notre fondateur"></figure>'
        data = self.extract(html, role="project", url="https://agency.example/audit-seo-gratuit/")
        self.assertEqual(data["inferred_role"], "agency")
        self.assertEqual([(r["url"], r["client_name"]) for r in data["references"]], [("https://acme.example/", "Maison Acme")])

    def test_archive_resource_keeps_evidence_without_becoming_client_site(self):
        data = self.extract('<main><h1>Maison Acme</h1><a href="https://acme.example/">Visiter le site</a><p>Preuve historique : <a href="https://web.archive.org/web/20250301000000/https://acme.example/">archive du 1er mars 2025</a></p></main>', role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual([r["url"] for r in data["references"]], ["https://acme.example/"])
        resource = next(r for r in data["ignored_links"] if r["reason"] == "archive_resource")
        self.assertIn("20250301000000", resource["url"])
        self.assertIn("Preuve historique", resource["context"])

    def test_app_stores_keep_evidence_without_inventing_the_client_website(self):
        google_play = "https://play.google.com/store/apps/details?id=com.example.visitacme"
        apple_apps = "https://apps.apple.com/fr/app/visit-acme/id123456789"
        html = '<main><h1>Visit Acme</h1><p>Notre réalisation pour Visit Acme, application mobile.</p><a href="%s">Voir le projet sur Google Play</a><a href="%s">Voir sur App Store</a></main>' % (google_play, apple_apps)
        data = self.extract(html, role="project", url="https://agency.example/realisations/visit-acme/")
        self.assertEqual([(ref["url"], ref["state"]) for ref in data["references"]], [(None, "unresolved")])
        self.assertEqual(data["references"][0]["client_name"], "Visit Acme")
        resources = [link for link in data["ignored_links"] if link["reason"] == "app_store_resource"]
        self.assertEqual({link["url"] for link in resources}, {google_play, apple_apps})
        self.assertTrue(all(link["href"] == link["url"] and link["locator"] and "Visit Acme" in link["context"] for link in resources))

    def test_app_store_filter_uses_exact_hosts_and_keeps_an_actual_client_site(self):
        html = '<main><h1>Maison Acme</h1><a href="https://acme.example/">Visiter le site</a><a href="https://play.google.com/store/apps/details?id=com.example.acme">Google Play</a><a href="https://apps.apple.com.evil.example/">Autre site client déclaré</a></main>'
        data = self.extract(html, role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual({ref["url"] for ref in data["references"]}, {"https://acme.example/", "https://apps.apple.com.evil.example/"})
        self.assertEqual(len([link for link in data["ignored_links"] if link["reason"] == "app_store_resource"]), 1)

    def test_agency_booking_profile_before_header_is_not_a_client_of_the_project(self):
        html = '''<div id="site"><div id="bt-rdv">
        <a href="https://calendly.com/agency-example" title="Prendre RDV">RDV</a></div>
        <header><a href="/">Agence</a></header><div id="content">
        <h1>Création d'un site WordPress</h1><h2>U-Turn Truck</h2>
        <section><h2>Le contexte</h2><p>Création du premier site institutionnel de notre client U-Turn Truck.</p>
        <a href="https://www.u-turn-truck.example/">Voir en ligne</a></section></div></div>'''
        data = self.extract(html, role="project", url="https://agency.example/creation/uturn-truck-site-web-wordpress/")
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://www.u-turn-truck.example/"])
        ignored = next(link for link in data["ignored_links"] if link["reason"] == "booking_profile_resource")
        self.assertEqual(ignored["url"], "https://calendly.com/agency-example")
        self.assertEqual(ignored["href"], ignored["url"])
        self.assertEqual(ignored["anchor"], "RDV")
        self.assertIn("RDV", ignored["context"])
        self.assertTrue(ignored["locator"])

    def test_calendly_corporate_site_remains_attributable_without_profile_conflation(self):
        data = self.extract('<main><h1>Calendly</h1><p>Création du site de notre client Calendly.</p><a href="https://calendly.com/">Voir le site du client</a><a href="https://calendly.com/agency-example/meeting">Prendre rendez-vous avec l’agence</a></main>',
                            role="project", url="https://agency.example/realisations/calendly/")
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://calendly.com/"])
        self.assertEqual(data["references"][0]["state"], "candidate")
        self.assertEqual([link["url"] for link in data["ignored_links"] if link["reason"] == "booking_profile_resource"],
                         ["https://calendly.com/agency-example/meeting"])

    def test_inline_wordpress_theme_article_is_a_resource_and_actual_client_remains(self):
        html = '''<main><h1>Position zéro</h1>
        <p>Au départ, le site de Position 0 était basé sur le
        <a href="https://publisher.example/neve/">thème WordPress Neve</a>.
        Il comportait peu de pages.</p>
        <section><h2>Le site WordPress de Position zéro en images</h2>
        <p>Découvrez le résultat après sa refonte par notre équipe.</p>
        <a href="https://position-zero.example/">Découvrir le site de Position Zéro</a></section></main>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/position-zero/")
        self.assertEqual([ref["url"] for ref in data["references"]], ["https://position-zero.example/"])
        resource = next(link for link in data["ignored_links"] if link["reason"] == "technical_resource_citation")
        self.assertEqual(resource["href"], "https://publisher.example/neve/")
        self.assertEqual(resource["anchor"], "thème WordPress Neve")
        self.assertIn("Au départ", resource["context"])
        self.assertTrue(resource["locator"])

    def test_biographical_company_link_is_ambiguous_but_personal_site_cta_is_candidate(self):
        html = '''<main><h1>Alex Exemple</h1>
        <p>Alex Exemple, spécialiste WordPress et fondateur de
        <a href="https://publisher.example/">Maison Publisher</a>,
        utilise également notre outil sur son site personnel.</p>
        <section><h2>Le site d’Alex Exemple</h2>
        <a href="https://alex-exemple.example/">Découvrir le site d’Alex Exemple</a></section></main>'''
        data = self.extract(html, role="project", url="https://agency.example/realisations/alex-exemple/")
        refs = {ref["url"]: ref for ref in data["references"]}
        self.assertEqual(refs["https://publisher.example/"]["state"], "ambiguous")
        self.assertEqual(refs["https://publisher.example/"]["attribution_limit"], "biographical_third_party_citation")
        self.assertEqual(refs["https://alex-exemple.example/"]["state"], "candidate")
        self.assertIn("fondateur", refs["https://publisher.example/"]["context"])

    def test_profile_cta_with_different_online_domain_stays_ambiguous_with_exact_evidence(self):
        target = 'https://Naapo.net/user/treethemes?ref=project#details'
        for cta in ('View Website', 'WEBSITE'):
            for online in ('naapothemes.net', 'treethemes.com'):
                with self.subTest(cta=cta, online=online):
                    html = f'''<main><article><h1>3D Logo</h1>
                    <div><p>Client: Templatemonster Users</p>
                    <p>Online: <a href="/">{online}</a></p>
                    <a href="{target}">{cta}</a></div>
                    <section><h2>Client Alpha</h2><p>Création du site de notre client.</p>
                    <a href="https://client.example/">Visiter le site</a></section></article></main>'''
                    data = self.extract(html, role='project', url='https://agency.example/portfolio/3d-logo/')
                    refs = {ref['url']: ref for ref in data['references']}
                    profile = refs[target]
                    self.assertEqual(profile['state'], 'ambiguous')
                    self.assertEqual(profile['attribution_limit'], 'third_party_profile_online_mismatch')
                    self.assertEqual(profile['target_kind'], 'third_party_profile')
                    self.assertEqual(profile['href'], target)
                    self.assertEqual(profile['fetch_url'], 'https://naapo.net/user/treethemes?ref=project')
                    self.assertEqual(profile['anchor'], cta)
                    self.assertEqual(profile['attribution_evidence']['declared_online'], 'Online: ' + online)
                    self.assertEqual(profile['attribution_evidence']['client_label'], 'Client: Templatemonster Users')
                    self.assertTrue(profile['locator'] and profile['attribution_evidence']['locator'])
                    self.assertIn('Templatemonster Users', profile['context'])
                    self.assertEqual(refs['https://client.example/']['state'], 'candidate')
                    self.assertNotIn(target, [ref['url'] for ref in data['references'] if ref['state'] == 'candidate'])
                    self.assertFalse(any(link['url'] == target for link in data['ignored_links']))

    def test_profile_mismatch_requires_the_observed_host_route_and_local_metadata(self):
        cases = [('https://naapo.net/', '<p>Client: Alpha</p><p>Online: client.example</p>'),
                 ('https://naapo.net/user/treethemes/projects/', '<p>Client: Alpha</p><p>Online: client.example</p>'),
                 ('https://naapo.net/user-profile/treethemes', '<p>Client: Alpha</p><p>Online: client.example</p>'),
                 ('https://naapo.net.client.example/user/treethemes', '<p>Client: Alpha</p><p>Online: client.example</p>'),
                 ('https://client.example/user/treethemes', '<p>Client: Alpha</p><p>Online: other.example</p>'),
                 ('https://naapo.net/user/treethemes', '<p>Client: Alpha</p>'),
                 ('https://naapo.net/user/treethemes', '<p>Online: client.example</p>'),
                 ('https://naapo.net/user/treethemes', '<p>Client: Alpha</p><p>Online: www.naapo.net/user/treethemes</p>'),
                 ('https://naapo.net/user/treethemes', '<p>Client: Alpha</p><p hidden>Online: client.example</p>')]
        for target, fields in cases:
            with self.subTest(target=target, fields=fields):
                html = f'<main><article><h1>Client Alpha</h1>{fields}<a href="{target}">View Website</a></article></main>'
                ref = next(ref for ref in self.extract(html, role='project')['references'] if ref['url'] == target)
                self.assertEqual(ref['state'], 'candidate')
                self.assertNotIn('third_party_profile', ref.get('attribution_limit', ''))

    def test_profile_metadata_in_a_neighbouring_case_cannot_limit_a_real_client_cta(self):
        target = 'https://naapo.net/user/treethemes'
        html = f'''<main><h1>Nos réalisations</h1><section>
        <article><h2>Autre projet</h2><p>Client: Templatemonster Users</p><p>Online: other.example</p></article>
        <article><h2>Client Alpha</h2><p>Création du site de notre client.</p>
        <a href="{target}">View Website</a></article></section></main>'''
        ref = next(ref for ref in self.extract(html)['references'] if ref['url'] == target)
        self.assertEqual(ref['state'], 'candidate')
        self.assertNotIn('attribution_limit', ref)

    def test_botify_client_cta_with_template_in_its_project_description_remains_candidate(self):
        html = '''<main><h1>Botify</h1><p>Création d’un template pour le site WordPress de notre client.</p>
        <a href="https://www.botify.com/">Visiter le site</a></main>'''
        ref = self.extract(html, role='project', url='https://agency.example/realisations/botify/')['references'][0]
        self.assertEqual((ref['url'], ref['state']), ('https://www.botify.com/', 'candidate'))
        self.assertNotIn('attribution_limit', ref)

    def test_profile_reanalysis_keeps_original_claims_reviews_wordpress_and_observation_proofs(self):
        import hashlib
        import json
        import tempfile
        from unittest.mock import patch
        from wp_public_triage.pipeline import configuration, record_page
        from wp_public_triage.qualification import qualify_batch
        from wp_public_triage.reanalysis import reextract_batch
        from wp_public_triage.storage import Store

        source = 'https://agency.example/portfolio/3d-logo/'
        target = 'https://Naapo.net/user/treethemes'
        html = f'''<main><article><h1>3D Logo</h1><p>Client: Templatemonster Users</p>
        <p>Online: <a href="/">naapothemes.net</a></p><a href="{target}">View Website</a>
        <section><h2>Client Alpha</h2><p>Création du site de notre client.</p>
        <a href="https://client.example/">Visiter le site</a></section></article></main>'''

        def page(url, text):
            return {'requested_url': url, 'final_url': url, 'status': 200, 'text': text,
                    'content_type': 'text/html; charset=UTF-8', 'fetched_at': '2026-11-29T14:00:00+00:00',
                    'sha256': hashlib.sha256(text.encode()).hexdigest(), 'redirects': [], 'truncated': False}

        for decision in ('accepted', 'rejected'):
            with self.subTest(decision=decision), tempfile.TemporaryDirectory() as directory:
                store = Store(Path(directory) / 'fixture.sqlite3')
                try:
                    batch = store.create_batch(configuration(), source='import')
                    with store.transaction():
                        agency = store.agency('https://agency.example/', 'Agence fixture')
                        task_id = store.enqueue(batch, agency, source, 'project')
                    task = store.one('SELECT * FROM tasks WHERE id=?', (task_id,))
                    with patch('wp_public_triage.references.EXTRACTOR_VERSION', 'references-18'), \
                            patch('wp_public_triage.references._third_party_profile_mismatch', return_value=None):
                        observation = record_page(store, task, page(source, html))
                        for client in store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='client'", (batch,)):
                            record_page(store, client, page(client['url'], '<meta name="generator" content="WordPress 6.9"><h1>Client</h1>'))
                    qualify_batch(store, batch)
                    relation = store.one("SELECT r.id FROM relations r JOIN sites s ON s.id=r.site_id WHERE s.identity_key='https://naapo.net'")
                    store.review(relation['id'], decision, 'Décision humaine historique à conserver')
                    claims = store.rows('SELECT * FROM claims ORDER BY id')
                    reviews = store.rows('SELECT * FROM reviews ORDER BY id')
                    technical = store.rows('SELECT * FROM technical_analyses ORDER BY id')
                    raw = store.rows('SELECT id,task_id,observed_at,page_json,raw_expires_at FROM observations ORDER BY id')
                    tasks = store.rows('SELECT id,url,kind,state FROM tasks ORDER BY id')
                    self.assertTrue(any(json.loads(row['result_json'])['cms']['state'] == 'detected' for row in technical))
                    with patch('socket.create_connection', side_effect=AssertionError('No network in reanalysis fixture')):
                        self.assertEqual(reextract_batch(store, batch)['network_calls'], 0)
                    extraction = json.loads(store.one('SELECT extraction_json FROM observations WHERE id=?', (observation,))['extraction_json'])
                    profile = next(ref for ref in extraction['references'] if ref.get('url') == target)
                    self.assertEqual((profile['state'], profile['attribution_limit']),
                                     ('ambiguous', 'third_party_profile_online_mismatch'))
                    self.assertTrue(any(ref.get('url') == 'https://client.example/' and ref['state'] == 'candidate'
                                        for ref in extraction['references']))
                    for claim in claims:
                        self.assertEqual(store.one('SELECT * FROM claims WHERE id=?', (claim['id'],)), claim)
                    self.assertEqual(store.rows('SELECT * FROM reviews ORDER BY id'), reviews)
                    self.assertEqual(store.rows('SELECT * FROM technical_analyses ORDER BY id'), technical)
                    self.assertEqual(store.rows('SELECT id,task_id,observed_at,page_json,raw_expires_at FROM observations ORDER BY id'), raw)
                    self.assertEqual(store.rows('SELECT id,url,kind,state FROM tasks ORDER BY id'), tasks)
                    self.assertFalse(store.one("SELECT id FROM sites WHERE identity_key='https://naapothemes.net'"))
                    self.assertEqual(reextract_batch(store, batch)['observations_reanalyzed'], 0)
                finally:
                    store.close()

    def test_biography_with_explicit_local_web_service_keeps_the_real_client(self):
        data = self.extract('<main><h1>Maison Acme</h1><p>Alex est fondateur de <a href="https://acme.example/">Maison Acme</a>, qui nous a confié la refonte de son site WordPress.</p></main>',
                            role="project", url="https://agency.example/realisations/acme/")
        self.assertEqual(data["references"][0]["state"], "candidate")
        self.assertEqual(data["references"][0]["relationship_kind"], "site_creation_claim")

    def test_industrial_on_site_work_is_not_website_creation(self):
        html = '''<h1>Logo et identité visuelle de Métal Acme</h1><section><h2>Le contexte</h2>
        <p>Notre client propose étude, conception, fabrication et montage sur site d’équipements industriels.</p>
        <p>Métal Acme nous a confié la refonte de son identité visuelle et la création d’un nouveau logo.</p>
        <a href="https://metal-acme.example/">Voir en ligne</a></section>'''
        data = self.extract(html, role="project", url="https://agency.example/creation/metal-acme-logo-design/")
        self.assertEqual(data["references"][0]["state"], "candidate")
        self.assertEqual(data["references"][0]["relationship_kinds"], ["portfolio_claim"])
        self.assertNotIn("site_creation_claim", data["references"][0]["relationship_kinds"])

    def test_portfolio_service_categories_are_not_individual_case_studies(self):
        data = self.extract('<h1>Nos réalisations</h1><a href="/realisations/refonte/">Refonte</a><a href="/realisations/migration/">Migration</a><a href="/realisations/acme/">Maison Acme</a>')
        self.assertEqual([r["role"] for r in data["internal_links"]], ["portfolio", "portfolio", "project"])

    def test_tma_training_and_seo_filters_keep_project_names_separate(self):
        html = '''<h1>Nos réalisations</h1>
        <a href="/realisations/tma/">TMA</a>
        <a href="/realisations/formation/">Formation</a>
        <a href="/realisations/seo/">SEO</a>
        <article><h2>Centre Formation Acme</h2>
          <a href="/realisations/centre-formation-acme/">Voir le cas</a></article>'''
        data = self.extract(html)
        self.assertEqual([(link["url"], link["role"]) for link in data["internal_links"]], [
            ("https://agency.example/realisations/tma/", "portfolio"),
            ("https://agency.example/realisations/formation/", "portfolio"),
            ("https://agency.example/realisations/seo/", "portfolio"),
            ("https://agency.example/realisations/centre-formation-acme/", "project"),
        ])
        for label in ("tma", "formation", "seo"):
            with self.subTest(label=label):
                archive = self.extract('<h1>%s</h1><a href="/realisations/acme/">Maison Acme</a>' % label,
                                       role="project", url="https://agency.example/realisations/%s/" % label)
                self.assertEqual(archive["inferred_role"], "portfolio")
                self.assertEqual(archive["internal_links"][0]["role"], "project")

    def test_portfolio_intro_article_does_not_become_an_unresolved_client(self):
        html = '''<main><h1>Refonte</h1><article><div>// RÉALISATIONS · REFONTE</div>
        <h2>Rafraîchir votre présence en ligne</h2><p>La refonte de nos sites WordPress.</p></article>
        <section><a href="/realisations/acme/" aria-label="Maison Acme"><img alt="Aperçu"></a>
        <a href="/realisations/beta/" aria-label="Studio Beta"><div style="background-image:url(/beta.jpg)"></div></a></section></main>'''
        for role in ("portfolio", "project"):
            with self.subTest(role=role):
                data = self.extract(html, role=role, url="https://agency.example/realisations/refonte/")
                self.assertEqual(data["inferred_role"], "portfolio")
                self.assertEqual([(r["client_name"], r["project_url"]) for r in data["references"]], [("Maison Acme", "https://agency.example/realisations/acme/"), ("Studio Beta", "https://agency.example/realisations/beta/")])

    def test_miscellaneous_service_links_on_portfolio_do_not_become_projects(self):
        html = '<h1>Nos références</h1><section><h2>Pour votre réseau</h2><a href="/store-locator/">Localisateur de points de vente</a></section><div class="card"><h2>Acme</h2><a href="/acme/">Découvrir le projet</a></div><a href="/politique-de-confidentialite/">Politique de confidentialité</a>'
        data = self.extract(html)
        self.assertEqual([(r["url"], r["role"]) for r in data["internal_links"]], [("https://agency.example/acme/", "project"), ("https://agency.example/politique-de-confidentialite/", "qualification")])

    def test_challenge_never_produces_references_or_service_evidence(self):
        data = self.extract('<title>Just a moment...</title><h1>Agence WordPress à Lyon</h1><article><h2>Client</h2><a href="https://client.example/">Voir le site</a></article>')
        self.assertTrue(data["coverage"]["challenge"])
        self.assertEqual(data["references"], [])
        self.assertEqual(data["wordpress_evidence"], [])


if __name__ == "__main__":
    unittest.main()
