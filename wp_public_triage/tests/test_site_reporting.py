"""Site views preserve proofs, competing CMS signals and recent collection limits."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.site_reporting import site_report


def relation(number=1, agency=1, site=1, url="https://client.example", decision=None):
    return {"id": number, "agency_id": agency, "site_id": site, "site": url,
            "review": {"decision": decision} if decision else None,
            "claims": [{"id": number, "batch_id": "batch", "automatic_assessment": None,
                        "data": {"state": "candidate", "source_url": f"https://agency-{agency}.example/project/"}}]}


def observation(number=1, url="https://client.example/", date="2026-11-21T10:00:00+00:00", cms="WordPress", state="detected"):
    return {"observation_id": number, "task_id": number, "agency_id": 1,
            "site": "https://client.example", "url": url, "observed_at": date,
            "analyzed_at": "2026-11-22T10:00:00+00:00", "result": {
                "source_url": url, "analyzer_version": "fixture-1", "title": "Client",
                "cms": {"state": state, "name": cms, "candidates": [cms] if cms else [], "evidence": []},
                "public_state": {"state": "observable" if cms else "blocked", "coverage": "complete" if cms else "none", "status": 200 if cms else None},
                "technologies": [{"name": "WooCommerce"}] if cms == "WordPress" else [],
            }}


class SiteReportTests(unittest.TestCase):
    def test_one_site_keeps_two_agencies_proofs_and_conflicting_human_reviews(self):
        first = relation(decision="accepted")
        second = relation(2, 2, decision="rejected")
        old = {"id": 9, "batch_id": "old-batch", "automatic_assessment": None, "data": {"state": "candidate"}}
        excluded = {"id": 10, "batch_id": "batch", "automatic_assessment": {"state": "excluded"}, "data": {"state": "candidate"}}
        first["claims"].extend([old, excluded])
        rows = site_report([first, second], [observation()], "batch")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["agency_ids"], [1, 2])
        self.assertEqual(rows[0]["claim_ids"], [1, 2])
        self.assertEqual(len(rows[0]["sources"]), 2)
        self.assertEqual(rows[0]["human_decision"], "mixed")
        self.assertEqual(len(rows[0]["reviews"]), 2)

    def test_newer_blocked_same_url_does_not_reuse_old_wordpress_conclusion(self):
        first = observation()
        blocked = observation(2, date="2026-11-22T10:00:00+00:00", cms=None, state="unknown")
        first["analyzed_at"] = "2026-11-23T10:00:00+00:00"
        result = site_report([relation()], [blocked, first], "batch")[0]
        self.assertEqual(result["cms"]["state"], "unknown")
        self.assertEqual(result["public_state"]["state"], "blocked")
        self.assertEqual(result["technologies"], [])
        self.assertEqual(len(result["technical_observations"]), 2)

    def test_different_pages_with_competing_cms_remain_ambiguous(self):
        rows = [observation(), observation(2, "https://client.example/shop/", cms="Shopify", state="probable")]
        result = site_report([relation()], rows, "batch")[0]
        self.assertEqual(result["cms"]["state"], "ambiguous")
        self.assertIsNone(result["cms"]["name"])
        self.assertEqual(result["cms"]["candidates"], ["Shopify", "WordPress"])

    def test_missing_analysis_is_distinct_from_missing_observation(self):
        row = observation()
        row["result"] = None
        before = site_report([relation()], [row], "batch")[0]
        self.assertEqual(before["public_state"]["state"], "not_analyzed")
        after = site_report([relation()], [], "batch")[0]
        self.assertEqual(after["public_state"]["state"], "not_observed")

    def test_external_components_do_not_become_local_technology_and_scope_is_dated(self):
        row = observation()
        row["result"]["technologies"] = [
            {"name": "WooCommerce", "evidence": [{"scope": "external"}]},
            {"name": "Astro", "evidence": [{"scope": "declared"}]},
        ]
        result = site_report([relation()], [row], "batch")[0]
        self.assertEqual(result["technologies"], ["Astro"])
        self.assertEqual(result["external_technology_hints"], ["WooCommerce"])
        self.assertEqual(result["batch_id"], "batch")
        self.assertEqual(result["scope"], "batch_observations")

    def test_conflicting_generators_on_another_page_are_not_hidden_by_latest_page(self):
        conflict = observation(1, cms=None, state="ambiguous")
        conflict["result"]["cms"]["candidates"] = ["WordPress", "Drupal"]
        latest = observation(2, "https://client.example/contact/", date="2026-11-22T10:00:00+00:00")
        result = site_report([relation()], [conflict, latest], "batch")[0]
        self.assertEqual(result["cms"]["state"], "ambiguous")
        self.assertEqual(result["cms"]["candidates"], ["Drupal", "WordPress"])

    def test_aliases_are_not_merged_and_inactive_relations_are_omitted(self):
        alias = relation(2, 1, 2, "https://www.client.example")
        inactive = relation(3, 1, 3, "https://old.example")
        inactive["claims"][0]["automatic_assessment"] = {"state": "excluded"}
        result = site_report([relation(), alias, inactive], [], "batch")
        self.assertEqual(len(result), 2)
        self.assertEqual({row["site"] for row in result}, {"https://client.example", "https://www.client.example"})

    def test_qualify_cli_exports_one_site_without_credentials_or_network(self):
        from wp_public_triage.cli import main
        from wp_public_triage.pipeline import configuration, run_batch
        from wp_public_triage.storage import Store
        from wp_public_triage.tests.test_pipeline import AGENCY_A, CONTACT, SHOP, FakeCollector, fixtures
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "corpus.sqlite3"
            output = Path(directory) / "exports"
            pages = fixtures()
            for target in (SHOP, CONTACT):
                pages[target]["text"] += '<meta name="generator" content="WordPress 6.8">'
            with Store(database) as store:
                batch = store.create_batch(configuration(), source="import")
                store.add_discovery(batch, "import", "fixture", {"url": AGENCY_A})
                run_batch(store, batch, collector=FakeCollector(pages), progress=lambda _: None)
                relation_id = store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")["id"]
                store.review(relation_id, "rejected", "Décision humaine de fixture conservée")
            with patch("socket.create_connection", side_effect=AssertionError("No network")), \
                 patch("wp_public_triage.cli.load_credentials") as credentials, \
                 patch("wp_public_triage.cli.DataForSEOClient") as client, \
                 patch("sys.stdout", new_callable=io.StringIO):
                for _ in range(2):
                    self.assertEqual(main(["--db", str(database), "qualify", batch, "--out", str(output)]), 0)
            credentials.assert_not_called()
            client.assert_not_called()
            with (output / "sites.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["cms"], "WordPress")
            self.assertEqual(rows[0]["decision_humaine"], "rejected")
            report = json.loads((output / "corpus.json").read_text())
            self.assertEqual(len(report["sites"]), 1)
            self.assertEqual(len(report["qualification"]["observations"]), 2)
            with Store(database) as store:
                self.assertEqual(store.one("SELECT COUNT(*) AS n FROM technical_analyses")["n"], 2)
                self.assertEqual(store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 1)
                self.assertEqual(store.api_totals()["calls"], 0)


if __name__ == "__main__":
    unittest.main()
