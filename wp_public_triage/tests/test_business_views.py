"""Direct discovery shares identities without fabricating agency relationships."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import business_configuration, run_business
from wp_public_triage.business_review import review_business
from wp_public_triage.dashboard import snapshot, site_detail, sites_csv
from wp_public_triage.exporting import batch_report, export_batch
from wp_public_triage.pipeline import configuration, import_sources, run_batch
from wp_public_triage.refresh import create_refresh, run_refresh
from wp_public_triage.review import add_note, add_to_list, create_list
from wp_public_triage.storage import Store, now
from wp_public_triage.tests.test_business import BusinessClient
from wp_public_triage.tests.test_pipeline import AGENCY_A, CLIENT, FakeCollector, fixtures, html_page


def business_pages(url=CLIENT):
    entity = {"@type": "Plumber", "url": url, "name": "Plomberie Acme",
              "address": {"@type": "PostalAddress", "streetAddress": "12 rue Exemple", "postalCode": "69002", "addressLocality": "Lyon"}}
    html = '<meta name="generator" content="WordPress 6.8"><h1>Plomberie Acme</h1><p>Notre entreprise de plomberie intervient à Lyon.</p>'
    html += '<script type="application/ld+json">' + json.dumps(entity) + '</script>'
    return {url: html_page(url, html, fetched_at=now())}


class BusinessViewTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in business view fixtures"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.directory.cleanup()

    def direct(self, activity="plombier"):
        batch = self.store.create_batch({**business_configuration(activity=activity), "poll_seconds": 0}, source="business")
        client = BusinessClient(items=[{"url": CLIENT, "title": "Plomberie Acme Lyon", "rank": 1}])
        run_business(self.store, batch, client=client, collector=FakeCollector(business_pages()), progress=lambda _: None)
        return batch

    def test_direct_report_has_business_evidence_and_no_fake_agency(self):
        batch = self.direct()
        report = batch_report(self.store, batch)
        self.assertEqual(report["agencies"], [])
        self.assertEqual(report["relations"], [])
        self.assertEqual(len(report["sites"]), 1)
        site = report["sites"][0]
        self.assertEqual(site["business"]["qualification"]["name"], "Plomberie Acme")
        self.assertEqual(site["business"]["qualification"]["location_state"], "address_observed")
        self.assertEqual(site["cms"]["name"], "WordPress")
        self.assertEqual(site["agency_ids"], [])
        self.assertEqual(site["relation_ids"], [])
        summary = self.store.summary(batch)
        self.assertEqual(summary["qualified_businesses"], 1)
        self.assertEqual(summary["agencies"], 0)
        self.assertFalse(summary["acceptance"]["met"])
        self.assertEqual(report["provenance"]["discoveries"][0]["automatic_selection"], "business_candidate")

    def test_shared_client_identity_keeps_agency_review_notes_and_list(self):
        parent = self.store.create_batch(configuration(), source="import")
        source = Path(self.directory.name) / "sources.txt"
        source.write_text(AGENCY_A)
        import_sources(self.store, parent, source)
        run_batch(self.store, parent, collector=FakeCollector(fixtures()), progress=lambda _: None)
        relation = self.store.one("SELECT * FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "rejected", "Décision agence de fixture")
        selected = create_list(self.store, "À examiner")
        add_to_list(self.store, selected["id"], relation["site_id"])
        add_note(self.store, relation["site_id"], "Note de revue existante")
        counts = {t: self.store.one("SELECT COUNT(*) AS n FROM " + t)["n"] for t in ("sites", "relations", "claims", "reviews")}
        batch = self.direct()
        current = snapshot(self.store, batch)["sites"][0]
        self.assertEqual(current["site_id"], relation["site_id"])
        self.assertEqual(len(current["lists"]), 1)
        self.assertEqual(current["notes_count"], 1)
        self.assertEqual(current["human_decision"], "not_reviewed")
        self.assertEqual({t: self.store.one("SELECT COUNT(*) AS n FROM " + t)["n"] for t in counts}, counts)
        target = current["business"]["target_id"]
        review_business(self.store, target, "accepted", "Identité et adresse de fixture contrôlées")
        self.assertTrue(self.store.summary(batch)["acceptance"]["met"])
        self.assertEqual(snapshot(self.store, parent)["sites"][0]["human_decision"], "rejected")
        self.assertEqual(snapshot(self.store, batch)["sites"][0]["human_decision"], "accepted")

    def test_human_business_decision_survives_same_scope_but_not_different_activity(self):
        first = self.direct()
        target = snapshot(self.store, first)["sites"][0]["business"]["target_id"]
        review_business(self.store, target, "rejected", "Entreprise hors périmètre de cette revue")
        second = self.direct()
        self.assertEqual(snapshot(self.store, second)["sites"][0]["human_decision"], "rejected")
        other = self.direct(activity="chauffagiste")
        self.assertEqual(snapshot(self.store, other)["sites"][0]["human_decision"], "not_reviewed")
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_reviews")["n"], 1)

    def test_refresh_and_exports_preserve_business_provenance(self):
        batch = self.direct()
        site = snapshot(self.store, batch)["sites"][0]
        refresh = create_refresh(self.store, batch, [site["site_id"]])
        run_refresh(self.store, refresh, collector=FakeCollector(business_pages()), progress=lambda _: None)
        current = snapshot(self.store, batch)["sites"][0]
        self.assertEqual(current["observation_source_batch_id"], refresh)
        self.assertEqual(current["business"]["target_id"], site["business"]["target_id"])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM claims")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM relations")["n"], 0)
        self.assertTrue(self.store.one("SELECT evidence_json FROM task_edges WHERE task_id IN (SELECT id FROM tasks WHERE batch_id=?)", (refresh,)))
        detail = site_detail(self.store, batch, site["site_id"])
        self.assertEqual(detail["business"]["qualification"]["identity_state"], "observed")
        output = Path(self.directory.name) / "export"
        export_batch(self.store, batch, output)
        report = json.loads((output / "corpus.json").read_text())
        self.assertEqual(len(report["sites"]), 1)
        self.assertTrue(all("text" not in o["page"] for o in report["provenance"]["observations"]))

    def test_review_validation_and_separation(self):
        batch = self.direct()
        target = snapshot(self.store, batch)["sites"][0]["business"]["target_id"]
        for args in ((True, "accepted", "Texte"), (2 ** 100, "accepted", "Texte"), (target, "accepted", ""), (target, [], "Texte")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                review_business(self.store, *args)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM business_reviews")["n"], 0)

    def test_agency_portfolio_commands_cannot_reclassify_business(self):
        from wp_public_triage.pipeline import extend_batch
        batch = self.direct()
        for action in (lambda: extend_batch(self.store, batch), lambda: run_batch(self.store, batch)):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM relations")["n"], 0)

    def test_activity_cannot_enable_advanced_paid_search_operators(self):
        for activity in ("site:example.com plombier", '"plombier"', "plombier | chauffagiste"):
            with self.subTest(activity=activity), self.assertRaises(ValueError):
                business_configuration(activity=activity)

    def test_excluded_direct_target_cannot_be_refreshed_as_active_business(self):
        batch = self.direct()
        site = snapshot(self.store, batch)["sites"][0]
        with patch("wp_public_triage.business.business_selection", return_value="directory_candidate"):
            with self.assertRaises(ValueError):
                create_refresh(self.store, batch, [site["site_id"]])


if __name__ == "__main__":
    unittest.main()
