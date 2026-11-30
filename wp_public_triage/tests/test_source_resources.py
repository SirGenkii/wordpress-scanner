"""Static portfolio links keep their provenance without consuming HTML visits."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.pipeline import (
    STATIC_SOURCE_REASON, _queue_links, _skip_static_source,
    _static_source_resource, configuration, record_page, run_batch,
)
from wp_public_triage.storage import Store, now
from wp_public_triage.tests.test_pipeline import FakeCollector, html_page


ROOT = "https://agency.example/"
PORTFOLIO = ROOT + "realisations/"
IMAGE = ROOT + "wp-content/uploads/client.JPG?size=large"


class SourceResourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temporary.name) / "triage.sqlite3")
        self.batch = self.store.create_batch(configuration(), source="import")
        with self.store.transaction():
            self.agency = self.store.agency(ROOT, "Agence de fixture")
            self.parent = self.store.enqueue(self.batch, self.agency, PORTFOLIO,
                                             "portfolio", priority=0)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No real network"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temporary.cleanup()

    def task(self, task_id):
        return self.store.one("SELECT * FROM tasks WHERE id=?", (task_id,))

    def observed_parent(self):
        return record_page(self.store, self.task(self.parent),
                           html_page(PORTFOLIO, "<h1>Nos réalisations</h1>", fetched_at=now()))

    def test_real_portfolio_cards_skip_images_and_keep_html_room_and_exact_edges(self):
        # The parser really classifies these image-only cards as projects.
        text = '''<h1>Nos réalisations</h1>
          <article><h2>Maison Acme</h2><a href="/wp-content/uploads/client.JPG?size=large#photo">
          <img alt="Maison Acme" src="/logo.png">Voir le projet</a></article>
          <article><h2>Maison Gamma</h2><a href="/wp-content/uploads/gamma.jpg">Voir le projet</a></article>
          <article><h2>Maison Beta</h2><a href="/realisations/beta/">Voir le projet</a></article>'''
        config = {**configuration(), "max_pages_per_agency": 2, "max_projects_per_agency": 1}
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (json.dumps(config), self.batch))
        project = ROOT + "realisations/beta/"
        collector = FakeCollector({PORTFOLIO: html_page(PORTFOLIO, text, fetched_at=now()),
                                   project: html_page(project, "<h1>Maison Beta</h1>", fetched_at=now())})
        result = run_batch(self.store, self.batch, collector=collector, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(collector.calls, [PORTFOLIO, project])
        resources = self.store.rows("SELECT * FROM tasks WHERE error=? ORDER BY id", (STATIC_SOURCE_REASON,))
        self.assertEqual(len(resources), 2)
        self.assertTrue(all(row["state"] == "skipped" and row["attempts"] == 0 for row in resources))
        resource = next(row for row in resources if row["url"] == IMAGE)
        edge = self.store.one("SELECT * FROM task_edges WHERE task_id=?", (resource["id"],))
        evidence = json.loads(edge["evidence_json"])
        self.assertEqual(edge["parent_task_id"], self.parent)
        self.assertEqual(evidence["href"], "/wp-content/uploads/client.JPG?size=large#photo")
        self.assertEqual(evidence["url"], IMAGE + "#photo")
        self.assertEqual(evidence["fetch_url"], IMAGE)
        observation = self.store.one("SELECT * FROM observations WHERE task_id=?", (self.parent,))
        extraction = json.loads(observation["extraction_json"])
        self.assertEqual(len([link for link in extraction["deferred_links"] if link["reason"] == "static_resource"]), 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations")["n"], 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls")["n"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM api_calls")["n"], 0)

    def test_pending_internal_resource_recovery_is_idempotent_without_ledger_or_history_changes(self):
        observation = self.observed_parent()
        with self.store.transaction():
            resource = self.store.enqueue(self.batch, self.agency, IMAGE, "project", depth=1,
                parent_task_id=self.parent, evidence={"href": "/wp-content/uploads/client.JPG?size=large#photo"})
            relation = self.store.claim(self.agency, observation,
                                       {"url": "https://client.example/", "state": "candidate"})
            self.store.db.execute("INSERT INTO site_notes(site_id,body,actor,created_at) VALUES (?,?,?,?)",
                (self.store.site("https://client.example/"), "Vérification à poursuivre", "owner", now()))
        self.store.review(relation, "rejected", "Attribution examinée et exclue", actor="owner")
        before = {table: self.store.rows("SELECT * FROM " + table) for table in
                  ("task_edges", "observations", "extraction_history", "claims", "reviews", "site_notes", "api_calls", "http_calls")}
        config = deepcopy(self.store.batch(self.batch)["config"])
        collector = FakeCollector({})
        first = run_batch(self.store, self.batch, collector=collector, progress=lambda _: None)
        second = run_batch(self.store, self.batch, collector=collector, progress=lambda _: None)
        self.assertEqual(first["batch"]["state"], "complete")
        self.assertEqual(second["batch"]["state"], "complete")
        self.assertEqual(collector.calls, [])
        self.assertEqual(self.task(resource)["state"], "skipped")
        self.assertEqual(self.task(resource)["attempts"], 0)
        self.assertEqual(self.task(resource)["error"], STATIC_SOURCE_REASON)
        self.assertEqual(self.store.batch(self.batch)["config"], config)
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows, table)

    def test_repeat_links_keep_multiple_provenances_and_one_resource_task(self):
        observation = self.observed_parent()
        link = {"role": "project", "href": "/wp-content/uploads/client.JPG?size=large#photo",
                "url": IMAGE + "#photo", "fetch_url": IMAGE, "anchor": "Maison Acme"}
        with self.store.transaction():
            other = self.store.enqueue(self.batch, self.agency, ROOT + "references/", "portfolio")
            for parent in (self.parent, self.parent, other):
                _queue_links(self.store, self.task(parent), {"internal_links": [link]}, observation)
        resource = self.store.rows("SELECT * FROM tasks WHERE url=?", (IMAGE,))
        self.assertEqual(len(resource), 1)
        self.assertEqual(resource[0]["state"], "skipped")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM task_edges WHERE task_id=?", (resource[0]["id"],))["n"], 2)

    def test_client_and_explicit_resource_destinations_are_still_observed(self):
        self.observed_parent()
        root_image = ROOT + "explicit.jpg"
        client_image = "https://client.example/published.pdf"
        explicit_project = ROOT + "explicit-project.pdf"
        with self.store.transaction():
            self.store.enqueue(self.batch, self.agency, root_image, "agency")
            self.store.enqueue(self.batch, self.agency, explicit_project, "project",
                               evidence={"kind": "explicit_source"})
            self.store.enqueue(self.batch, self.agency, client_image, "client",
                               parent_task_id=self.parent, evidence={"href": client_image})
        collector = FakeCollector({url: html_page(url, "", content_type="application/pdf", fetched_at=now())
                                   for url in (root_image, client_image, explicit_project)})
        run_batch(self.store, self.batch, collector=collector, progress=lambda _: None)
        self.assertEqual(set(collector.calls), {root_image, client_image, explicit_project})
        states = self.store.rows("SELECT state,error FROM tasks WHERE url IN (?,?,?)",
                                (root_image, client_image, explicit_project))
        self.assertTrue(all(row["state"] == "blocked" and row["error"] != STATIC_SOURCE_REASON for row in states))

    def test_existing_observation_and_mixed_explicit_provenance_are_preserved(self):
        self.observed_parent()
        with self.store.transaction():
            resource = self.store.enqueue(self.batch, self.agency, IMAGE, "project", parent_task_id=self.parent)
        record_page(self.store, self.task(resource), html_page(IMAGE, "", status=404, fetched_at=now()))
        with self.store.transaction():
            self.store.db.execute("UPDATE tasks SET state='pending' WHERE id=?", (resource,))
            self.assertFalse(_skip_static_source(self.store, self.task(resource)))
        self.assertEqual(self.task(resource)["state"], "pending")
        self.assertIsNotNone(self.store.one("SELECT id FROM observations WHERE task_id=?", (resource,)))
        with self.store.transaction():
            other = self.store.enqueue(self.batch, self.agency, ROOT + "mixed.jpg", "project", parent_task_id=self.parent)
            self.store.enqueue(self.batch, self.agency, ROOT + "mixed.jpg", "project", evidence={"explicit": True})
            self.assertFalse(_skip_static_source(self.store, self.task(other)))
        self.assertEqual(self.task(other)["state"], "pending")

    def test_suffix_policy_is_narrow_and_does_not_guess_content_from_query_or_directory(self):
        for url in (IMAGE, ROOT + "brochure.PDF?download=1", ROOT + "animation.mp4"):
            with self.subTest(url=url):
                self.assertTrue(_static_source_resource(url))
        for url in (ROOT + "realisations/team/", ROOT + "project.jpg/", ROOT + "download?file=logo.jpg",
                    ROOT + "image.jpg.php", ROOT + "realisation-logo", ROOT + "data%2Ejpg"):
            with self.subTest(url=url):
                self.assertFalse(_static_source_resource(url))


if __name__ == "__main__":
    unittest.main()
