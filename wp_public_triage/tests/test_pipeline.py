"""End-to-end synthetic batches: attribution, provenance, resume and shared budgets.

Every collection is stubbed. No real domain, account or credential file is used.
"""
from copy import deepcopy
import csv
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from wp_public_triage.dataforseo import ProviderError
from wp_public_triage.exporting import export_batch
from wp_public_triage.pipeline import configuration, import_sources, run_batch
from wp_public_triage.storage import BudgetExceeded, Store, site_key


AGENCY_A = "https://agency-a.example/"
AGENCY_B = "https://agency-b.example/"
CLIENT = "https://client.example/"
SHOP = CLIENT + "boutique?lang=fr"
CONTACT = CLIENT + "contact/"


def html_page(url, text, **extra):
    result = {"requested_url": url, "final_url": url, "profile": "direct",
              "fetched_at": "2026-11-20T00:00:00+00:00", "redirects": [],
              "status": 200, "text": text, "content_type": "text/html",
              "sha256": "fixture", "truncated": False, "compressed": False,
              "requests": 1}
    result.update(extra)
    return result


def fixtures(agencies=(AGENCY_A,)):
    result = {}
    for agency in agencies:
        result[agency] = html_page(agency, '''<meta name="generator" content="Other CMS">
          <h1>Agence créative</h1><p>Nous proposons la création de sites WordPress.</p>
          <address>12 rue des Érables, 69002 Lyon</address>
          <nav><a href="/realisations/">Nos réalisations</a></nav>''')
        result[agency + "realisations/"] = html_page(agency + "realisations/", '''
          <h1>Nos réalisations</h1><article><h2>Maison Acme</h2>
          <a href="/realisations/acme/">Découvrir le projet</a></article>''')
        result[agency + "realisations/acme/"] = html_page(agency + "realisations/acme/", '''
          <h1>Maison Acme</h1><article><h2>Maison Acme</h2><p>Création du site vitrine.</p>
          <time datetime="2024-06">Juin 2024</time>
          <a href="https://client.example/boutique?lang=fr#produits">Visiter le site</a>
          <a href="https://client.example/contact/">Voir le site</a></article>
          <footer><a href="https://vendor.example/">Notre hébergeur</a></footer>''')
    result[SHOP] = html_page(SHOP, '<h1>Maison Acme : boutique actuelle</h1>')
    result[CONTACT] = html_page(CONTACT, '<h1>Maison Acme : contact</h1>')
    return result


class FakeCollector:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url, *, seconds, max_requests, before_request):
        self.calls.append(url)
        if url not in self.pages:
            raise AssertionError("Unplanned synthetic URL: " + url)
        # Persistent GET ledger is exercised separately, without artificial sleeps.
        return deepcopy(self.pages[url])


class FakeClient:
    def __init__(self, urls=(AGENCY_A,), fail_search=False):
        self.timeout = 30
        self.account_calls = 0
        self.search_calls = []
        self.urls = urls
        self.fail_search = fail_search

    def account(self):
        self.account_calls += 1
        return {"cost_usd": "0", "balance_usd": "1", "request_id": "fixture-account",
                "rate_limits": {}, "cost_limits": {}}

    def search(self, query, *, city):
        self.search_calls.append((query, city))
        if self.fail_search:
            raise ProviderError("Échéance API simulée", indeterminate=True)
        return {"cost_usd": "0.002", "request_id": "fixture-search-" + str(len(self.search_calls)),
                "items": [{"url": url, "title": "Agence de fixture", "description": "Offre à vérifier",
                           "rank": index + 1, "type": "organic"} for index, url in enumerate(self.urls)]}


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.path = self.root / "corpus.sqlite3"
        self.store = Store(self.path)
        # Any accidental use of a real socket in these tests is a failure.
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in pipeline fixtures"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.directory.cleanup()

    def imported(self, urls=(AGENCY_A,), **overrides):
        config = {**configuration(), **overrides}
        batch = self.store.create_batch(config, source="import")
        source = self.root / (batch + ".txt")
        source.write_text("# URLs supplied by an owner\n" + "\n".join(urls) + "\n")
        self.assertEqual(import_sources(self.store, batch, source), len(urls))
        return batch

    def run_fixture(self, batch, collector, **kwargs):
        return run_batch(self.store, batch, collector=collector, progress=lambda message: None, **kwargs)

    def test_import_agency_portfolio_project_client_with_exact_provenance(self):
        batch = self.imported()
        collector = FakeCollector(fixtures())
        summary = self.run_fixture(batch, collector)
        self.assertEqual(summary["batch"]["source"], "import")
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertEqual(summary["api_global"]["calls"], 0)
        self.assertEqual(collector.calls[:3], [AGENCY_A, AGENCY_A + "realisations/", AGENCY_A + "realisations/acme/"])
        self.assertEqual(set(collector.calls[-2:]), {SHOP, CONTACT})
        home = self.store.one("SELECT o.extraction_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?", (batch, AGENCY_A))
        extraction = json.loads(home["extraction_json"])
        self.assertTrue(extraction["wordpress_evidence"])
        self.assertEqual(extraction["location_evidence"][0]["kind"], "address")
        claims = self.store.rows("SELECT c.data_json,t.url FROM claims c JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id JOIN relations r ON r.id=c.relation_id WHERE r.site_id IS NOT NULL")
        self.assertEqual(len(claims), 2)
        evidence = [json.loads(claim["data_json"]) for claim in claims]
        self.assertEqual({claim["url"] for claim in claims}, {AGENCY_A + "realisations/acme/"})
        self.assertEqual({ref["url"] for ref in evidence}, {SHOP + "#produits", CONTACT})
        for ref in evidence:
            self.assertEqual(ref["source_url"], AGENCY_A + "realisations/acme/")
            self.assertEqual(ref["source_observed_at"], "2026-11-20T00:00:00+00:00")
            self.assertEqual(ref["relationship_kind"], "site_creation_claim")
            self.assertEqual(ref["service_date"], "2024-06")
            self.assertTrue(ref["locator"])
            self.assertIn("Maison Acme", ref["context"])
            self.assertFalse(ref["partial_source"])
        self.assertIsNone(self.store.one("SELECT * FROM sites WHERE identity_key='https://vendor.example'"))
        target_task = self.store.one("SELECT id FROM tasks WHERE batch_id=? AND url=? AND kind='client'", (batch, SHOP))
        chain = []
        current = target_task["id"]
        while current:
            task = self.store.one("SELECT kind FROM tasks WHERE id=?", (current,))
            chain.append(task["kind"])
            edge = self.store.one("SELECT parent_task_id,discovery_id FROM task_edges WHERE task_id=? ORDER BY id LIMIT 1", (current,))
            self.assertIsNotNone(edge)
            if edge["parent_task_id"] is None:
                self.assertIsNotNone(edge["discovery_id"])
            current = edge["parent_task_id"]
        self.assertEqual(chain, ["client", "project", "portfolio", "agency"])

    def test_two_agencies_two_batches_share_one_site_without_losing_link_claims(self):
        pages = fixtures((AGENCY_A, AGENCY_B))
        first = self.imported((AGENCY_A, AGENCY_B))
        self.run_fixture(first, FakeCollector(pages))
        second = self.imported((AGENCY_A, AGENCY_B))
        self.run_fixture(second, FakeCollector(pages))
        client = self.store.one("SELECT * FROM sites WHERE identity_key=?", (site_key(CLIENT),))
        self.assertIsNotNone(client)
        relations = self.store.rows("SELECT * FROM relations WHERE site_id=?", (client["id"],))
        self.assertEqual(len(relations), 2)
        claims = self.store.rows("SELECT c.* FROM claims c JOIN relations r ON r.id=c.relation_id WHERE r.site_id=?", (client["id"],))
        self.assertEqual(len(claims), 8)
        self.assertEqual(len({json.loads(claim["data_json"])["locator"] for claim in claims}), 2)
        before = self.store.db.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        collector = FakeCollector(pages)
        self.run_fixture(second, collector)
        self.assertEqual(collector.calls, [])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], before)

    def test_resume_reopens_database_recovers_running_task_without_refetching_finished(self):
        batch = self.imported()
        first_collector = FakeCollector(fixtures())
        self.run_fixture(batch, first_collector, stop_after=1)
        self.assertEqual(first_collector.calls, [AGENCY_A])
        task = self.store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending' ORDER BY id LIMIT 1", (batch,))
        with self.store.transaction():
            self.store.db.execute("UPDATE tasks SET state='running',attempts=1 WHERE id=?", (task["id"],))
        self.store.close()
        self.store = Store(self.path)
        collector = FakeCollector(fixtures())
        summary = self.run_fixture(batch, collector)
        self.assertEqual(summary["batch"]["state"], "complete")
        self.assertNotIn(AGENCY_A, collector.calls)
        self.assertEqual(self.store.one("SELECT state,attempts FROM tasks WHERE id=?", (task["id"],)), {"state": "done", "attempts": 2})
        count = self.store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        self.run_fixture(batch, collector)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], count)

    def test_api_results_are_reused_after_stop_and_resume(self):
        batch = self.store.create_batch(configuration())
        client = FakeClient()
        collector = FakeCollector(fixtures())
        self.run_fixture(batch, collector, client=client, stop_after=1)
        self.assertEqual(client.account_calls, 1)
        self.assertEqual(len(client.search_calls), 3)
        self.assertEqual(self.store.api_totals(), {"calls": 4, "committed_microusd": 6000})
        resumed_client = FakeClient()
        resumed_collector = FakeCollector(fixtures())
        self.run_fixture(batch, resumed_collector, client=resumed_client)
        self.assertEqual(resumed_client.account_calls, 0)
        self.assertEqual(resumed_client.search_calls, [])
        self.assertNotIn(AGENCY_A, resumed_collector.calls)
        self.assertEqual(self.store.api_totals()["calls"], 4)
        discoveries = self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
        self.assertEqual(len(discoveries), 3)
        home = self.store.one("SELECT id FROM tasks WHERE batch_id=? AND kind='agency'", (batch,))
        self.assertEqual(len(self.store.rows("SELECT * FROM task_edges WHERE task_id=? AND discovery_id IS NOT NULL", (home["id"],))), 3)

    def test_query_timeout_is_reserved_and_never_repeated_automatically(self):
        batch = self.store.create_batch(configuration())
        client = FakeClient(fail_search=True)
        first = self.run_fixture(batch, FakeCollector({}), client=client)
        self.assertEqual(first["batch"]["state"], "provider_error")
        self.assertEqual(client.account_calls, 1)
        self.assertEqual(len(client.search_calls), 1)
        record = self.store.one("SELECT * FROM api_calls WHERE operation='search'")
        self.assertEqual(record["state"], "indeterminate")
        self.assertIsNone(record["actual_microusd"])
        self.assertEqual(self.store.api_totals()["committed_microusd"], 2000)
        second_client = FakeClient()
        self.run_fixture(batch, FakeCollector({}), client=second_client)
        self.assertEqual(second_client.account_calls, 0)
        self.assertEqual(second_client.search_calls, [])
        self.assertEqual(self.store.api_totals()["calls"], 2)

    def test_human_rejection_survives_resume_and_new_batch(self):
        first = self.imported()
        self.run_fixture(first, FakeCollector(fixtures()))
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "rejected", "Attribution examinée et exclue", actor="owner")
        self.run_fixture(first, FakeCollector(fixtures()))
        second = self.imported()
        self.run_fixture(second, FakeCollector(fixtures()))
        review = self.store.rows("SELECT * FROM reviews WHERE relation_id=?", (relation["id"],))
        self.assertEqual(len(review), 1)
        self.assertEqual(review[0]["decision"], "rejected")
        self.assertEqual(review[0]["reason"], "Attribution examinée et exclue")
        self.assertEqual(len(self.store.rows("SELECT * FROM relations WHERE site_id IS NOT NULL")), 1)

    def test_export_contains_both_batches_and_all_ancestor_observations_without_raw_html(self):
        pages = fixtures((AGENCY_A, AGENCY_B))
        for page in pages.values():
            page["text"] += "<!--RAW_PRIVATE_FIXTURE-->"
        first = self.imported((AGENCY_A, AGENCY_B))
        collector = FakeCollector(pages)
        self.run_fixture(first, collector)
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL ORDER BY id LIMIT 1")
        self.store.review(relation["id"], "rejected", "Attribution à vérifier", actor="owner")
        second = self.imported((AGENCY_A, AGENCY_B))
        self.run_fixture(second, collector)
        self.store.review(relation["id"], "accepted", "Référence et identité actuelles vérifiées", actor="owner")
        before_calls = list(collector.calls)
        output = self.root / "export"
        export_batch(self.store, second, output)
        self.assertEqual(collector.calls, before_calls)
        document = json.loads((output / "corpus.json").read_text())
        provenance = document["provenance"]
        self.assertEqual({task["batch_id"] for task in provenance["tasks"]}, {first, second})
        tasks = {task["id"]: task for task in provenance["tasks"]}
        observations = {row["id"]: row for row in provenance["observations"]}
        self.assertEqual({row["task_id"] for row in observations.values()}, set(tasks))
        for row in observations.values():
            self.assertNotIn("text", row["page"])
            self.assertNotIn("text", row["extraction"])
        for edge in provenance["task_edges"]:
            self.assertIn(edge["task_id"], tasks)
            if edge["parent_task_id"] is not None:
                self.assertIn(edge["parent_task_id"], tasks)
            if "observation_id" in edge["evidence"]:
                self.assertIn(edge["evidence"]["observation_id"], observations)
        relations = [row for row in document["relations"] if row["site_id"] is not None]
        self.assertEqual(len(relations), 2)
        self.assertEqual(sum(len(row["claims"]) for row in relations), 8)
        for row in relations:
            for claim in row["claims"]:
                self.assertIn(claim["observation_id"], observations)
        reviewed = next(row for row in relations if row["id"] == relation["id"])
        self.assertEqual(reviewed["review"]["decision"], "accepted")
        self.assertEqual([row["decision"] for row in reviewed["reviews"]], ["rejected", "accepted"])
        for filename in ("corpus.json", "references.csv", "summary.json"):
            contents = (output / filename).read_text(encoding="utf-8-sig")
            self.assertNotIn("RAW_PRIVATE_FIXTURE", contents)
            self.assertNotIn("<h1>", contents)

    def test_csv_neutralizes_formula_anchor_and_json_retains_exact_evidence(self):
        pages = fixtures()
        project = AGENCY_A + "realisations/acme/"
        pages[project]["text"] = pages[project]["text"].replace("Visiter le site", "=SUM(1,2)")
        batch = self.imported()
        collector = FakeCollector(pages)
        self.run_fixture(batch, collector)
        before = list(collector.calls)
        output = self.root / "csv-export"
        export_batch(self.store, batch, output)
        self.assertEqual(collector.calls, before)
        with (output / "references.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        dangerous = next(row for row in rows if row["url_client_exacte"] == SHOP + "#produits")
        self.assertEqual(dangerous["ancre"], "'=SUM(1,2)")
        document = json.loads((output / "corpus.json").read_text())
        claim = next(claim for relation in document["relations"] for claim in relation["claims"] if claim["data"].get("url") == SHOP + "#produits")
        self.assertEqual(claim["data"]["anchor"], "=SUM(1,2)")
        self.assertEqual(claim["data"]["url"], SHOP + "#produits")

    def test_finished_processing_does_not_claim_acceptance_before_human_review(self):
        batch = self.store.create_batch(configuration())
        summary = self.run_fixture(batch, FakeCollector(fixtures()), client=FakeClient())
        self.assertTrue(summary["processing_finished"])
        self.assertEqual(summary["acceptance"]["qualified_agencies"], 1)
        self.assertEqual(summary["acceptance"]["reviewed_sites"], 0)
        self.assertFalse(summary["acceptance"]["met"])
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "accepted", "Prestation publiée et site actuel examinés")
        accepted = self.store.summary(batch)
        self.assertEqual(accepted["acceptance"]["reviewed_sites"], 1)
        self.assertTrue(accepted["acceptance"]["met"])

    def test_import_only_does_not_complete_real_discovery_acceptance(self):
        batch = self.imported()
        self.run_fixture(batch, FakeCollector(fixtures()))
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "accepted", "Référence et identité examinées")
        summary = self.store.summary(batch)
        self.assertEqual(summary["acceptance"]["qualified_agencies"], 1)
        self.assertEqual(summary["acceptance"]["reviewed_sites"], 1)
        self.assertFalse(summary["acceptance"]["met"])

    def test_partial_evidence_is_preserved_without_following_client_links(self):
        pages = fixtures()
        project = AGENCY_A + "realisations/acme/"
        pages[project]["truncated"] = True
        collector = FakeCollector(pages)
        batch = self.imported()
        self.run_fixture(batch, collector)
        self.assertNotIn(SHOP, collector.calls)
        self.assertNotIn(CONTACT, collector.calls)
        self.assertEqual(self.store.one("SELECT state FROM tasks WHERE batch_id=? AND url=?", (batch, project))["state"], "partial")
        refs = self.store.rows("SELECT data_json FROM claims WHERE relation_id IN (SELECT id FROM relations WHERE site_id IS NOT NULL)")
        self.assertTrue(refs)
        self.assertTrue(all(json.loads(row["data_json"])["partial_source"] for row in refs))

    def test_refused_page_is_blocked_not_an_empty_successful_observation(self):
        batch = self.imported()
        self.run_fixture(batch, FakeCollector({AGENCY_A: html_page(AGENCY_A, "Forbidden", status=403)}))
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (batch,))
        self.assertEqual(task["state"], "blocked")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 0)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "ledger.sqlite3"
        self.store = Store(self.path)
        self.first = self.store.create_batch(configuration())
        self.second = self.store.create_batch(configuration())

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def test_twenty_calls_limit_is_shared_by_all_batches_and_idempotent(self):
        for number in range(20):
            call, fresh = self.store.reserve_api(self.first if number % 2 else self.second,
                                                  "search", "fixture query " + str(number), "0.002")
            self.assertTrue(fresh)
            self.store.finish_api(call["id"], result={"cost_usd": "0.002"})
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(self.first, "search", "twenty-first", "0.002")
        existing, fresh = self.store.reserve_api(self.second, "search", "fixture query 0", "0.002")
        self.assertFalse(fresh)
        self.assertEqual(existing["state"], "done")
        self.assertEqual(self.store.api_totals(), {"calls": 20, "committed_microusd": 40000})

    def test_cost_cap_counts_indeterminate_reservations_across_batches(self):
        call, _ = self.store.reserve_api(self.first, "search", "large reservation fixture", "0.09")
        self.store.finish_api(call["id"], error="Response lost", indeterminate=True)
        with self.assertRaises(BudgetExceeded):
            self.store.reserve_api(self.second, "search", "would exceed cap", "0.02")
        self.assertEqual(self.store.api_totals()["committed_microusd"], 90000)

    def test_atomic_reservations_do_not_overspend_when_two_connections_race(self):
        barrier = threading.Barrier(2)
        outcomes = []
        def reserve(batch, query):
            with Store(self.path) as own_store:
                barrier.wait(timeout=3)
                try:
                    own_store.reserve_api(batch, "search", query, "0.06")
                    outcomes.append("reserved")
                except BudgetExceeded:
                    outcomes.append("limited")
        threads = [threading.Thread(target=reserve, args=(self.first, "first")),
                   threading.Thread(target=reserve, args=(self.second, "second"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(outcomes, ["reserved", "limited"])
        self.assertEqual(self.store.api_totals()["committed_microusd"], 60000)

    def test_interrupted_api_is_not_reissued_and_review_requires_a_reason(self):
        call, _ = self.store.reserve_api(self.first, "search", "interrupted", "0.002")
        self.store.recover(self.first)
        same, fresh = self.store.reserve_api(self.first, "search", "interrupted", "0.002")
        self.assertFalse(fresh)
        self.assertEqual(same["state"], "indeterminate")
        self.assertEqual(same["id"], call["id"])
        with self.assertRaises(ValueError):
            self.store.review(1, "rejected", " ")

    def test_get_budget_is_persistent_and_shared_across_reopened_store(self):
        config = {**configuration(), "max_gets": 1}
        batch = self.store.create_batch(config, source="import")
        with self.store.transaction():
            agency = self.store.agency(AGENCY_A, "Agence de fixture")
            task = self.store.enqueue(batch, agency, AGENCY_A, "agency")
        self.store.reserve_get(batch, task, AGENCY_A)
        with Store(self.path) as another:
            with self.assertRaises(BudgetExceeded):
                another.reserve_get(batch, task, AGENCY_A)
            self.assertEqual(another.summary(batch)["http_attempts"], 1)


if __name__ == "__main__":
    unittest.main()
