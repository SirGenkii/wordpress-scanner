"""Preuves géographiques multi-villes : HTML observé, jamais le résultat SERP."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.campaigns import campaign_configuration
from wp_public_triage.pipeline import run_batch
from wp_public_triage.reanalysis import reextract_batch
from wp_public_triage.references import EXTRACTOR_VERSION, extract_page
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, FakeCollector, html_page


CITIES = ["Annecy", "Grenoble", "Saint-Étienne"]
HTML = '''<h1>Agence créative</h1><meta name="generator" content="Other CMS">
<p>Nous proposons la création de sites WordPress.</p>
<address>12 rue des Érables, 74000 Annecy</address>
<p>Nous intervenons à Grenoble.</p>
<section class="portfolio"><h2>Nos clients</h2><article><h3>Maison Acme</h3>
<address>3 rue du Client, 42000 Saint-Étienne</address></article></section>'''


class CampaignGeographyTests(unittest.TestCase):
    def test_each_search_city_keeps_its_own_source_without_client_address_leak(self):
        data = extract_page(AGENCY_A, HTML, city=" / ".join(CITIES), cities=CITIES, role="agency")
        self.assertEqual({(evidence["search_city"], evidence["kind"]) for evidence in data["location_evidence"]},
                         {("Annecy", "address"), ("Grenoble", "service_area")})
        self.assertTrue(all(evidence["excerpt"] and evidence["locator"] for evidence in data["location_evidence"]))
        self.assertTrue(data["wordpress_evidence"])
        # The publisher's own CMS is not required; each service offer is still
        # independently extracted from its own visible wording.
        no_offer = extract_page(AGENCY_A, '<meta name="generator" content="WordPress 6.7"><address>12 rue Exemple, 74000 Annecy</address>',
                                city=" / ".join(CITIES), cities=CITIES, role="agency")
        self.assertEqual(no_offer["wordpress_evidence"], [])
        self.assertEqual(no_offer["location_evidence"][0]["search_city"], "Annecy")

    def test_search_scope_without_observed_address_never_establishes_an_address(self):
        data = extract_page(AGENCY_A, '<h1>Agence WordPress Grenoble</h1><p>Nous intervenons à Grenoble et Annecy.</p>',
                            city=" / ".join(CITIES), cities=CITIES, role="agency")
        self.assertFalse(any(evidence["kind"] == "address" for evidence in data["location_evidence"]))
        self.assertEqual(extract_page(AGENCY_A, '<h1>Agence créative</h1>', cities=CITIES)["location_evidence"], [])
        client = extract_page("https://client.example/", HTML, cities=CITIES, role="client")
        project = extract_page(AGENCY_A + "realisations/acme/", HTML, cities=CITIES, role="project")
        self.assertEqual(client["location_evidence"], [])
        self.assertEqual(project["location_evidence"], [])

    def test_collection_and_reextraction_share_city_rules_and_preserve_observation_date(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "corpus.sqlite3") as store, \
                patch("socket.create_connection", side_effect=AssertionError("No network in geography fixtures")):
            config = campaign_configuration(CITIES)
            batch = store.create_batch(config, source="import")
            store.add_discovery(batch, "import", "fixture", {"url": AGENCY_A})
            page = html_page(AGENCY_A, HTML, fetched_at=now())
            run_batch(store, batch, collector=FakeCollector({AGENCY_A: page}), progress=lambda _: None)
            observation = store.one("SELECT * FROM observations")
            extracted = json.loads(observation["extraction_json"])
            expected = extracted["location_evidence"]
            self.assertEqual({evidence["search_city"] for evidence in expected}, {"Annecy", "Grenoble"})
            # A campaign started before the city fix stored v7. Retain that
            # history and demonstrate a cache-only migration to the new version.
            old = {**extracted, "extractor_version": "references-7", "location_evidence": []}
            with store.transaction():
                store.db.execute("DELETE FROM extraction_history WHERE observation_id=?", (observation["id"],))
                store.db.execute("INSERT INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json) VALUES (?,?,?,?)",
                                 (observation["id"], "references-7", now(), dumps(old)))
                store.db.execute("UPDATE observations SET extraction_json=? WHERE id=?", (dumps(old), observation["id"]))
            result = reextract_batch(store, batch)
            self.assertEqual(result["observations_reanalyzed"], 1)
            updated = store.one("SELECT * FROM observations WHERE id=?", (observation["id"],))
            self.assertEqual(json.loads(updated["extraction_json"])["location_evidence"], expected)
            self.assertEqual(updated["observed_at"], observation["observed_at"])
            self.assertEqual(json.loads(updated["page_json"])["fetched_at"], page["fetched_at"])
            self.assertEqual({row["extractor_version"] for row in store.rows("SELECT extractor_version FROM extraction_history")},
                             {"references-7", EXTRACTOR_VERSION})
            self.assertEqual(reextract_batch(store, batch)["observations_reanalyzed"], 0)


if __name__ == "__main__":
    unittest.main()
