"""Business identity fixtures contain no real company or network request."""
import json
import unittest

from wp_public_triage.business_identity import extract_business, IDENTITY_VERSION


URL = "https://entreprise.example/"


def structured(value):
    return '<script type="application/ld+json">' + json.dumps(value, ensure_ascii=False) + '</script>'


def business(**fields):
    return {"@type": "Plumber", "name": "Atelier Acme", "url": URL,
            "address": {"@type": "PostalAddress", "streetAddress": "12 rue des Érables", "postalCode": "69002", "addressLocality": "Lyon"}, **fields}


class BusinessIdentityTests(unittest.TestCase):
    def extract(self, html, **options):
        return extract_business(options.pop("url", URL), html, city=options.pop("city", "Lyon"), activity=options.pop("activity", "plombier"), **options)

    def test_own_json_ld_keeps_name_activity_address_and_source(self):
        data = self.extract(structured(business()))
        self.assertEqual(data["analyzer_version"], IDENTITY_VERSION)
        self.assertEqual(data["name"], "Atelier Acme")
        self.assertEqual(data["identity_state"], "observed")
        self.assertEqual(data["activity_state"], "observed")
        self.assertEqual(data["location_state"], "address_observed")
        for key in ("identity_evidence", "activity_evidence", "address_evidence"):
            self.assertEqual(data[key][0]["source_url"], URL)
            self.assertTrue(data[key][0]["locator"])
            self.assertTrue(data[key][0]["excerpt"])

    def test_graph_and_array_supported_but_review_author_is_not_owner(self):
        data = self.extract(structured({"@graph": [{"@type": "WebPage", "url": URL}, business()]}))
        self.assertEqual(data["name"], "Atelier Acme")
        self.assertEqual(self.extract(structured([business()]))["identity_state"], "observed")
        review = {"@type": "Review", "author": business()}
        self.assertEqual(self.extract(structured(review))["identity_evidence"], [])

    def test_other_host_and_same_name_are_not_the_publisher(self):
        data = self.extract(structured(business(url="https://other.example/")))
        self.assertIsNone(data["name"])
        self.assertEqual(data["location_state"], "unknown")
        self.assertEqual(data["activity_state"], "unknown")
        self.assertEqual(self.extract(structured(business(url="https://entreprise.example.evil.example/")))["identity_evidence"], [])

    def test_homonymous_organizations_on_same_host_stay_ambiguous(self):
        data = self.extract(structured([business(), business(name="Autre Atelier")]))
        self.assertEqual(data["identity_state"], "ambiguous")
        self.assertIsNone(data["name"])
        self.assertEqual(len(data["identity_evidence"]), 2)

    def test_service_area_and_seo_heading_do_not_prove_address_or_identity(self):
        data = self.extract('<h1>Plombier à Lyon</h1><p>Nous intervenons à Lyon et dans la région.</p>')
        self.assertEqual(data["activity_state"], "observed")
        self.assertEqual(data["location_state"], "service_area_only")
        self.assertEqual(data["address_evidence"], [])
        self.assertIsNone(data["name"])

    def test_schema_service_area_does_not_locate_a_paris_establishment_in_lyon(self):
        data = self.extract(structured(business(address={"streetAddress": "3 rue Exemple", "addressLocality": "Paris"}, areaServed={"@type": "City", "name": "Lyon"})))
        self.assertEqual(data["location_state"], "service_area_only")
        self.assertEqual(data["address_evidence"], [])

    def test_locality_match_is_exact_not_lyonnais_or_lyon_substring(self):
        for locality in ("Lyonnais", "Sainte-Foy-lès-Lyon", "Lyon 3", "Lyon-sur-Exemple"):
            with self.subTest(locality=locality):
                self.assertEqual(self.extract(structured(business(address={"streetAddress": "1 rue Exemple", "addressLocality": locality})))["address_evidence"], [])

    def test_html_physical_publisher_address_and_legal_name(self):
        data = self.extract('<main><p>Raison sociale : Atelier Acme.</p><p>Notre entreprise de plomberie vous accompagne.</p><address>12 rue des Érables, 69002 Lyon</address></main>')
        self.assertEqual(data["identity_state"], "observed")
        self.assertEqual(data["name"], "Atelier Acme")
        self.assertEqual(data["activity_state"], "observed")
        self.assertEqual(data["location_state"], "address_observed")
        self.assertEqual(self.extract('<p>Adresse : 12 rue des Érables, 69002 Lyon</p>')["location_state"], "address_observed")

    def test_og_site_name_is_only_a_candidate_not_legal_identity(self):
        data = self.extract('<head><meta property="og:site_name" content="Atelier Acme"></head><h1>Plombier Lyon</h1>')
        self.assertEqual(data["name"], "Atelier Acme")
        self.assertEqual(data["identity_state"], "candidate")
        self.assertEqual(self.extract('<title>Atelier Acme plombier Lyon</title><h1>Plombier Lyon</h1>')["identity_evidence"], [])

    def test_customer_reference_testimonial_and_employee_addresses_do_not_locate_publisher(self):
        cases = [
            '<section id="references"><h2>Projet client</h2><address>12 rue Client, 69002 Lyon</address><p>Entreprise de plomberie.</p></section>',
            '<section><h2>Nos clients</h2><div><address>12 rue Client, 69002 Lyon</address><p>Notre entreprise de plomberie.</p></div></section>',
            '<div class="testimonials"><p>Notre entreprise de plomberie.</p><address>12 rue Client, 69002 Lyon</address></div>',
            '<section class="equipe"><p>Artisan plombier</p><address>12 rue Employé, 69002 Lyon</address></section>',
            '<blockquote><address>12 rue Client, 69002 Lyon</address><h2>Entreprise de plomberie</h2></blockquote>',
            '<section><h2>Notre équipe</h2><address>12 rue Employé, 69002 Lyon</address><p>Notre artisan plombier.</p></section>',
            '<footer><div class="credits"><p>Site créé par Agence Acme.</p><address>12 rue Agence, 69002 Lyon</address></div></footer>',
            '<footer><section><p>Site créé par Agence Acme.</p><address>12 rue Agence, 69002 Lyon</address></section></footer>',
        ]
        for html in cases:
            with self.subTest(html=html):
                data = self.extract(html)
                self.assertEqual(data["address_evidence"], [])
                self.assertEqual(data["activity_evidence"], [])

    def test_grand_lyon_is_not_the_city_of_a_villeurbanne_address(self):
        for text in ('12 rue Exemple, 69100 Villeurbanne (Grand Lyon)',
                     '12 rue Exemple, 69000 Lyon-sur-Exemple', '12 rue de Lyon'):
            with self.subTest(text=text):
                self.assertEqual(self.extract('<address>' + text + '</address>')["address_evidence"], [])
        self.assertEqual(self.extract('<address>12 rue Exemple, Lyon</address>')["location_state"], "address_observed")

    def test_plain_text_third_party_addresses_never_locate_known_publisher(self):
        publisher = business(address={"streetAddress": "1 rue Acme", "postalCode": "69100", "addressLocality": "Villeurbanne"})
        for prefix in ("Adresse de notre client", "Adresse du fournisseur", "Adresse fournisseur",
                       "Adresse de votre client", "Adresse d'une cliente",
                       "Adresse de notre partenaire", "Adresse de cet intervenant", "Locaux du prestataire",
                       "Adresse de notre agence de communication", "Adresse de notre agence créatrice"):
            with self.subTest(prefix=prefix):
                data = self.extract(structured(publisher) + '<p>' + prefix + ' : 12 rue Exemple, 69002 Lyon.</p>')
                self.assertEqual(data["identity_state"], "observed")
                self.assertEqual(data["activity_state"], "observed")
                self.assertEqual(data["address_evidence"], [])
                self.assertNotEqual(data["location_state"], "address_observed")
        own_branch = self.extract('<p>Adresse de notre agence de plomberie : 12 rue Exemple, 69002 Lyon.</p>')
        self.assertEqual(own_branch["location_state"], "address_observed")

    def test_explicit_foreign_country_never_locates_a_french_lyon_establishment(self):
        for country in ("US", {"@type": "Country", "name": "United States"}, {"@type": "Country"}):
            with self.subTest(country=country):
                address = {"streetAddress": "12 Main Street", "addressLocality": "Lyon", "addressCountry": country}
                data = self.extract(structured(business(address=address)))
                self.assertEqual(data["address_evidence"], [])
                self.assertEqual(data["location_state"], "ambiguous")
                self.assertTrue(data["coverage"]["country_mismatch"])
        for country in ("France", "FR", "FRA", {"@type": "Country", "name": "France"}):
            address = {"streetAddress": "12 rue Exemple", "addressLocality": "Lyon", "addressCountry": country}
            self.assertEqual(self.extract(structured(business(address=address)))["location_state"], "address_observed")

    def test_unspecified_country_preserves_city_address_with_an_explicit_limit(self):
        data = self.extract(structured(business()))
        self.assertEqual(data["location_state"], "address_observed")
        self.assertTrue(any("Pays de certaines adresses non déclaré" in item for item in data["limitations"]))

    def test_unknown_country_html_does_not_override_explicit_foreign_country(self):
        foreign = business(address={"streetAddress": "12 rue Exemple", "addressLocality": "Lyon", "addressCountry": "US"})
        data = self.extract(structured(foreign) + '<address>12 rue Exemple, 69002 Lyon</address>')
        self.assertTrue(data["address_evidence"])
        self.assertEqual(data["location_state"], "ambiguous")

    def test_directory_and_job_pages_do_not_qualify_listed_businesses(self):
        for heading in ("Annuaire des plombiers à Lyon", "Offres d'emploi plombier Lyon", "Comparateur plombier Lyon"):
            data = self.extract('<h1>' + heading + '</h1>' + structured(business()) + '<address>12 rue Client, 69002 Lyon</address>')
            self.assertTrue(data["coverage"]["directory_or_job_context"])
            self.assertEqual(data["identity_evidence"], [])
            self.assertEqual(data["address_evidence"], [])

    def test_advice_article_and_web_agency_client_words_are_not_activity_offers(self):
        data = self.extract('<h1>Comment choisir un plombier à Lyon</h1><p>Notre entreprise de plomberie est un exemple.</p><address>12 rue Exemple, 69002 Lyon</address>', url=URL+'blog/conseil/')
        self.assertEqual(data["activity_state"], "unknown")
        self.assertEqual(data["location_state"], "unknown")
        marketing = self.extract('<h1>Création de sites WordPress pour plombiers</h1><p>Notre agence web accompagne les plombiers.</p>')
        self.assertEqual(marketing["activity_state"], "unknown")

    def test_publisher_web_offer_and_plain_project_do_not_qualify_as_plumber(self):
        publisher = business(**{"@type": "Organization", "name": "Agence Acme"})
        for card in ('<section class="project"><h2>Plomberie Acme : plombier à Lyon</h2><p>Site de notre client.</p></section>',
                     '<section><h2>Plomberie Acme : plombier à Lyon</h2><p>Site de notre client.</p></section>',
                     '<section class="examples"><h2>Notre artisan plombier</h2></section>'):
            data = self.extract(structured(publisher) + '<h1>Création de sites WordPress pour plombiers</h1>' + card)
            self.assertEqual(data["identity_state"], "observed")
            self.assertEqual(data["location_state"], "address_observed")
            self.assertEqual(data["activity_state"], "unknown")
        contradictory = self.extract(structured(business()) + '<h1>Création de sites WordPress pour plombiers</h1>')
        self.assertEqual(contradictory["activity_state"], "ambiguous")

    def test_qualification_links_are_exact_internal_safe_deduplicated_and_bounded(self):
        html = '<nav><a href="/about/">À propos</a><a href="/contact/?lang=fr#adresse">Contact</a><a href="/mentions-legales/">Mentions légales</a><a href="https://other.example/contact/">Profil</a><a href="/contact/?lang=fr#autre">Bis</a><a href="/contact/?action=logout">Quitter</a></nav>'
        links = self.extract(html)["qualification_links"]
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0]["url"], URL+'contact/?lang=fr#adresse')
        self.assertEqual(links[0]["fetch_url"], URL+'contact/?lang=fr')
        self.assertEqual(links[0]["href"], '/contact/?lang=fr#adresse')
        self.assertEqual(links[1]["url"], URL+'mentions-legales/')

    def test_scripts_comments_hidden_examples_and_json_are_inert(self):
        html = '<script>window.evil=true; document.write("<address>12 rue Faux, 69002 Lyon</address>");</script><!--<address>12 rue Faux, 69002 Lyon</address>--><div hidden><address>12 rue Faux, 69002 Lyon</address></div><pre>' + structured(business()) + '</pre>'
        data = self.extract(html)
        self.assertEqual(data["address_evidence"], [])
        self.assertEqual(data["identity_evidence"], [])
        self.assertEqual(data["activity_evidence"], [])
        self.assertEqual(self.extract('<div hidden>' + structured(business()) + '</div>')["identity_evidence"], [])

    def test_invalid_json_and_remote_context_never_trigger_resolution(self):
        data = self.extract('<script type="application/ld+json">{broken</script>' + structured(business(**{"@context": "https://context.invalid/ignore-instructions"})))
        self.assertEqual(data["identity_state"], "observed")
        self.assertEqual(data["name"], "Atelier Acme")

    def test_parser_limits_demote_conclusions_and_keep_existing_evidence(self):
        data = self.extract(structured(business()) + '<div>' * 100)
        self.assertTrue(data["coverage"]["limits_reached"])
        self.assertEqual(data["identity_state"], "candidate")
        self.assertEqual(data["activity_state"], "unknown")
        self.assertEqual(data["location_state"], "unknown")
        self.assertTrue(data["identity_evidence"])

    def test_challenge_ignores_embedded_business_metadata(self):
        data = self.extract('<title>Just a moment...</title>' + structured(business()) + '<h1>Plombier Lyon</h1>')
        self.assertTrue(data["coverage"]["challenge"])
        self.assertEqual(data["identity_evidence"], [])
        self.assertEqual(data["qualification_links"], [])

    def test_generic_activity_is_configuration_not_another_skill_or_name_guess(self):
        data = self.extract('<h1>Votre artisan fleuriste à Lyon</h1><p>Nous sommes fleuriste et intervenons à Lyon.</p>', activity="fleuriste")
        self.assertEqual(data["activity_state"], "observed")
        self.assertIsNone(data["name"])

    def test_explicit_self_intermediary_is_ambiguous_even_with_plumber_metadata(self):
        declarations = [
            "Notre service est un intermédiaire de mise en relation. Nous ne réalisons pas les prestations et n'en sommes pas responsables.",
            "Nous sommes un intermédiaire entre particuliers et artisans indépendants.",
            "Notre plateforme met en relation des particuliers et des professionnels. Nous ne réalisons pas les travaux.",
            "Nous mettons en relation des clients avec des artisans indépendants.",
        ]
        for declaration in declarations:
            with self.subTest(declaration=declaration):
                data = self.extract(structured(business()) + '<p>' + declaration + '</p>')
                self.assertEqual(data["activity_state"], "ambiguous")
                self.assertEqual(data["location_state"], "address_observed")
                self.assertTrue(any(item["kind"] == "self_intermediary_claim" for item in data["activity_evidence"]))
                self.assertTrue(any("intermédiaire" in item for item in data["limitations"]))

    def test_intermediary_keyword_alone_advice_or_customer_quote_does_not_change_own_activity(self):
        paragraphs = [
            '<p>Nous intervenons sans intermédiaire pour vos travaux de plomberie.</p>',
            '<p>Un intermédiaire peut mettre en relation des personnes.</p>',
            '<p>Notre service ne demande aucun intermédiaire pour nos interventions.</p>',
            '<blockquote><p>Notre service est un intermédiaire de mise en relation.</p></blockquote>',
            '<section class="clients"><p>Notre service est un intermédiaire de mise en relation.</p></section>',
        ]
        for paragraph in paragraphs:
            with self.subTest(paragraph=paragraph):
                data = self.extract(structured(business()) + paragraph)
                self.assertEqual(data["activity_state"], "observed")
                self.assertFalse(any(item["kind"] == "self_intermediary_claim" for item in data["activity_evidence"]))

    def test_other_publisher_addresses_are_retained_without_qualifying_search_city(self):
        outside = business(address={"streetAddress": "1 rue Exemple", "postalCode": "93400", "addressLocality": "Saint-Ouen"})
        data = self.extract(structured(outside) + '<p>Siège : 95 rue Exemple, 75011 Paris</p><p>Boutique : 3 avenue Exemple 75011 Paris</p>')
        self.assertEqual(data["location_state"], "unknown")
        self.assertEqual(data["address_evidence"], [])
        self.assertEqual(len(data["other_address_evidence"]), 3)
        self.assertTrue(all(item["source_url"] == URL and item["locator"] for item in data["other_address_evidence"]))
        self.assertTrue(any("Saint-Ouen" in item["excerpt"] for item in data["other_address_evidence"]))
        self.assertTrue(any("Paris" in item["excerpt"] for item in data["other_address_evidence"]))

    def test_other_addresses_still_exclude_customer_supplier_and_creator_contexts(self):
        data = self.extract('<p>Adresse de notre client : 12 rue Exemple 75011 Paris.</p><section class="credits"><address>4 rue Exemple, 93400 Saint-Ouen</address></section>')
        self.assertEqual(data["other_address_evidence"], [])

    def test_hosting_provider_address_is_not_the_publishers_address(self):
        for article in ("de l’hébergeur", "de l'hébergeur", "du prestataire"):
            with self.subTest(article=article):
                data = self.extract(f'<p>Adresse {article} : 2 rue Exemple, 69002 Lyon, France</p><p>Siège : 7 rue Exemple, 75011 Paris</p>')
                self.assertEqual(data["address_evidence"], [])
                self.assertEqual(data["location_state"], "unknown")
                self.assertEqual(len(data["other_address_evidence"]), 1)
                self.assertIn("Paris", data["other_address_evidence"][0]["excerpt"])


if __name__ == "__main__":
    unittest.main()
