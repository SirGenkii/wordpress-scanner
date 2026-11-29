"""Sélection expliquée des éditeurs, sans modifier les résultats ni utiliser le réseau."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from wp_public_triage.discovery import SELECTOR_VERSION, discovery_assessment, discovery_selection
from wp_public_triage.pipeline import configuration, seed_agencies
from wp_public_triage.storage import Store


class DiscoveryTests(unittest.TestCase):
    def test_known_intermediaries_keep_evidence_without_becoming_agencies(self):
        items = [
            {"url": "https://www.pagesjaunes.fr/annuaire/chambery-73/editeur-logiciel", "title": "Éditeur logiciel à Chambéry"},
            {"url": "https://www.pagesjaunes.fr/pros/12345678", "title": "Création Internet Agency à Chambéry"},
            {"url": "https://www.sortlist.fr/site-internet/clermont-ferrand", "title": "Clermont-Ferrand - Création de site internet"},
            {"url": "https://www.starofservice.com/annubis/savoie/chambery/redaction", "title": "Les 10 meilleurs rédacteurs web"},
            {"url": "https://www.agences-comm.fr/entreprise_localisation/savoie/chambery/", "title": "Votre agence de communication à Chambéry"},
        ]
        original = deepcopy(items)
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store:
            batch = store.create_batch(configuration(), source="import")
            for item in items:
                assessment = discovery_assessment(item)
                self.assertEqual(assessment["selection"], "directory_candidate")
                self.assertEqual(assessment["reason"], "excluded_directory")
                self.assertEqual(assessment["selector_version"], SELECTOR_VERSION)
                self.assertEqual(assessment["evidence"]["kind"], "known_directory_host")
                store.add_discovery(batch, "import", "agency WordPress fixture", item)
            seed_agencies(store, batch)
            self.assertEqual(len(store.rows("SELECT * FROM discoveries")), len(items))
            self.assertEqual(store.rows("SELECT * FROM organizations"), [])
            self.assertEqual(store.rows("SELECT * FROM tasks"), [])
            self.assertEqual(store.api_totals()["calls"], 0)
        self.assertEqual(items, original)

    def test_listing_titles_explain_exclusion_without_matching_an_agency_name(self):
        for title in ("Les meilleurs agences WordPress à Lyon", "Les 10 meilleurs rédacteurs web à Chambéry", "Top 20 agences de communication", "Annuaire des professionnels", "Comparatif des agences WordPress"):
            with self.subTest(title=title):
                result = discovery_assessment({"url": "https://listing.example/", "title": title})
                self.assertEqual(result["reason"], "excluded_directory")
        for item in (
            {"url": "https://annuaire-studio.example/", "title": "Agence Annuaire Studio - Création WordPress"},
            {"url": "https://annuaire-studio.example/", "title": "Annuaire Studio - Agence WordPress"},
            {"url": "https://blog-studio.example/agence-wordpress/", "title": "Blog Studio, agence WordPress"},
            {"url": "https://agency.example/creation-annuaire-wordpress/", "title": "Création d’annuaire WordPress pour votre organisation"},
            {"url": "https://agency.example/creation-blog-wordpress/", "title": "Création de blogs WordPress, agence web"},
            {"url": "https://pagesjaunes.fr.agency.example/", "title": "Agence WordPress"},
        ):
            with self.subTest(item=item):
                self.assertEqual(discovery_selection(item), "agency_candidate")

    def test_editorial_routes_do_not_turn_wordpress_mentions_into_an_offering(self):
        for path, title in (("/blog/", "Actualités SEO à Chambéry"), ("/blog/wordpress/", "WordPress"), ("/actualites/wordpress/", "Notre actualité WordPress"), ("/", "Comment choisir une agence WordPress")):
            with self.subTest(path=path):
                result = discovery_assessment({"url": "https://agency.example" + path, "title": title})
                self.assertEqual(result["selection"], "editorial_candidate")
                self.assertEqual(result["reason"], "excluded_editorial")
        self.assertEqual(discovery_selection({"url": "https://agency.example/blog/etudes-de-cas/acme/", "title": "Refonte WordPress de Maison Acme"}), "agency_candidate")
        self.assertEqual(discovery_selection({"url": "https://agency.example/wordpress/", "title": "Création de sites WordPress performants"}), "agency_candidate")

    def test_social_platforms_unresolved_results_and_invalid_urls_are_separate(self):
        self.assertEqual(discovery_assessment({"url": "https://fr.linkedin.com/company/agency/", "title": "Agence WordPress"})["reason"], "excluded_platform")
        self.assertEqual(discovery_selection({"url": "https://google.com/goto?url=opaque", "title": "Agence WordPress"}), "unresolved_redirect")
        self.assertEqual(discovery_selection({"url": "https://agency.example/", "resolution_state": "unresolved_redirect"}), "unresolved_redirect")
        for value in (None, {}, {"url": "file:///local"}, {"url": "https://user:secret@agency.example/"}):
            with self.subTest(value=value):
                self.assertEqual(discovery_selection(value), "invalid_url")

    def test_verified_freelance_routes_keep_explained_publisher_selection(self):
        for host,path,selection in (
            ('codeur.com','/projects','platform_candidate'),
            ('codeur.com','/projects/12345-projet-exemple','platform_candidate'),
            ('codeur.com','/developpeur/wordpress/ville-exemple','platform_candidate'),
            ('lesbonsfreelances.com','/freelances/developpeur/ville-exemple','directory_candidate'),
            ('jesuisnumerique.fr','/ville-exemple/cat/webmaster','directory_candidate'),
        ):
            for publisher in (host,'www.'+host):
                item={'url':'https://'+publisher+path+'?page=2#fiche','title':'Professionnel Exemple'}
                original=deepcopy(item)
                result=discovery_assessment(item)
                self.assertEqual(result['selection'],selection)
                self.assertEqual(result['evidence'],{'kind':'known_publisher_route','value':{'host':host,'path':path}})
                self.assertEqual(result['selector_version'],'agency-selection-3')
                self.assertEqual(item,original)

    def test_publisher_route_rules_preserve_unknown_roots_subdomains_and_real_neighbours(self):
        for host,path in (
            ('codeur.com','/'),('codeur.com','/projects-studio/'),('codeur.com','/developpeur-conseil/'),
            ('codeur.com','/developpeur/'),('lesbonsfreelances.com','/'),('lesbonsfreelances.com','/freelances/'),
            ('lesbonsfreelances.com','/profil/personne-exemple/'),('jesuisnumerique.fr','/'),
            ('jesuisnumerique.fr','/agence-creation/'),('codeur.com.agency.example','/projects/123'),
            ('codeur-agency.example','/projects/123'),('studio.codeur.com','/projects/123'),
            ('studio.lesbonsfreelances.com','/freelances/developpeur/ville'),
            ('agency.example','/ville/cat/webmaster'),('agency.example','/developpeur/web/ville'),
        ):
            with self.subTest(host=host,path=path):
                self.assertEqual(discovery_selection({'url':'https://'+host+path,'title':'Agence Exemple'}),'agency_candidate')


if __name__ == "__main__":
    unittest.main()
