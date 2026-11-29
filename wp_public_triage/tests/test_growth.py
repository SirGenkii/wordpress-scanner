"""Croissance sur corpus synthétique, sans identifiants ni accès réseau."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.growth import (
    CLIENT_LIMIT_REASON, GROWTH_CACHE_HOURS, GROWTH_LIMITS, _resource_page, _wordpress_link, create_growth,
    latest_growth, run_growth,
)
from wp_public_triage.pipeline import configuration, run_batch
from wp_public_triage.references import EXTRACTOR_VERSION
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import AGENCY_A, AGENCY_B, FakeCollector, html_page


class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in growth tests"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def parent(self, agencies=(AGENCY_A,), **limits):
        batch = self.store.create_batch({**configuration(), **limits}, source="import")
        for agency in agencies:
            self.store.add_discovery(batch, "import", "synthetic-owner-source", {"url": agency, "title": "Agence de fixture"})
        return batch

    def pages(self, agencies=(AGENCY_A,), projects=16, *, clients_per_project=1):
        pages = {}
        for agency_index, agency in enumerate(agencies):
            pages[agency] = html_page(agency, '<h1>Agence</h1><p>Création de sites WordPress.</p><a href="/realisations/">Nos réalisations</a>', fetched_at=now())
            cards = []
            for index in range(projects):
                project = agency + "realisations/client-%s/" % index
                cards.append('<article><h2>Maison %s</h2><a href="%s">Voir le projet client</a></article>' % (index, project))
                links = []
                for client_index in range(clients_per_project):
                    client = "https://client-%s-%s-%s.example/" % (agency_index, index, client_index)
                    links.append('<a href="%s">Visiter le site</a>' % client)
                    # Explicit strong WP evidence on half; weak on a quarter.
                    if index % 4 in {0, 1}:
                        marker = '<meta name="generator" content="WordPress 6.7">'
                    elif index % 4 == 2:
                        marker = '<script src="/wp-content/theme.js"></script>'
                    else:
                        marker = ''
                    pages[client] = html_page(client, marker + '<h1>Maison %s</h1>' % index, fetched_at=now())
                pages[project] = html_page(project, '<h1>Maison %s</h1><article><h2>Maison %s</h2><p>Création du site.</p>%s</article>' % (index, index, ''.join(links)), fetched_at=now())
            portfolio = agency + "realisations/"
            pages[portfolio] = html_page(portfolio, '<h1>Nos réalisations</h1>' + ''.join(cards), fetched_at=now())
        return pages

    def run_parent(self, batch, pages):
        return run_batch(self.store, batch, collector=FakeCollector(pages), progress=lambda _: None)

    def run_growth_fixture(self, batch, pages, **options):
        collector = FakeCollector(pages)
        result = run_growth(self.store, batch, collector=collector, progress=lambda _: None, **options)
        return result, collector

    def observations(self, batch):
        return self.store.rows("SELECT o.*,t.url,t.kind FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? ORDER BY o.id", (batch,))

    def config(self, batch, **updates):
        config = {**self.store.batch(batch)["config"], **updates}
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), batch))

    def historical_portal(self, *, source='dataforseo', max_pages=2, extra_unaccepted=False):
        root='https://www.codeur.com/'
        url=root+'projects'
        pages=self.pages((root,),projects=3)
        pages[url]=html_page(url,pages[root]['text'],fetched_at=now())
        if extra_unaccepted:
            project=root+'realisations/client-0/'
            pages[project]['text'] += '<a href="https://unaccepted-client.example/">Visiter le site</a>'
            pages['https://unaccepted-client.example/']=html_page('https://unaccepted-client.example/',
                '<meta name="generator" content="WordPress 6.7"><h1>Autre client</h1>',fetched_at=now())
        parent=self.store.create_batch({**configuration(),'max_pages_per_agency':max_pages,
                                        'max_clients_per_agency':0},source='import')
        self.store.add_discovery(parent,source,'historical-source',{'url':url,'title':'Source historique'})
        with patch('wp_public_triage.pipeline.discovery_selection',return_value='agency_candidate'):
            self.run_parent(parent,pages)
        return parent,pages

    def test_growth_does_not_allocate_portfolios_from_only_excluded_automatic_sources(self):
        parent,pages=self.historical_portal()
        before={table:self.store.rows('SELECT * FROM '+table) for table in ('discoveries','observations','claims','reviews')}
        batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        self.assertEqual(self.store.rows('SELECT * FROM tasks WHERE batch_id=?',(batch,)),[])
        result,collector=self.run_growth_fixture(batch,pages)
        self.assertEqual(collector.calls,[])
        source=result['growth']['source_selection'][0]
        self.assertFalse(source['eligible'])
        self.assertEqual(source['basis'],'excluded_automatic_discoveries')
        self.assertEqual(source['discoveries'][0]['assessment']['selection'],'platform_candidate')
        for table,rows in before.items():
            if table!='discoveries':
                self.assertEqual(self.store.rows('SELECT * FROM '+table),rows)
        self.assertEqual(self.store.api_totals()['calls'],0)

    def test_growth_keeps_explicit_import_override_without_changing_source_verdict(self):
        parent,pages=self.historical_portal(source='import')
        batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        result,collector=self.run_growth_fixture(batch,pages)
        self.assertGreater(result['growth']['observed_client_sites'],0)
        source=result['growth']['source_selection'][0]
        self.assertEqual(source['basis'],'explicit_import')
        self.assertTrue(source['eligible'])
        self.assertFalse(source['automatic_eligible'])
        self.assertTrue(all(d['assessment']['selection']=='platform_candidate' for d in source['discoveries']))
        self.assertEqual(self.store.rows('SELECT * FROM reviews'),[])
        self.assertEqual(self.store.api_totals()['calls'],0)

    def test_growth_preserves_another_admissible_provenance_for_the_same_source(self):
        parent,pages=self.historical_portal()
        other=self.store.create_batch(configuration(),source='import')
        url='https://www.codeur.com/agence-exemple/'
        discovery=self.store.add_discovery(other,'dataforseo','other-source',{'url':url,'title':'Agence Exemple'})
        pages[url]=html_page(url,pages['https://www.codeur.com/']['text'],fetched_at=now())
        batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        result,collector=self.run_growth_fixture(batch,pages)
        self.assertGreater(result['growth']['observed_client_sites'],0)
        source=result['growth']['source_selection'][0]
        self.assertEqual((source['eligible'],source['automatic_eligible'],source['basis']),(True,True,'automatic_candidate'))
        self.assertTrue(any(d['id']==discovery and d['batch_id']==other for d in source['discoveries']))
        self.assertTrue(self.store.one('SELECT id FROM task_edges WHERE discovery_id=? AND task_id IN (SELECT id FROM tasks WHERE batch_id=?)',(discovery,batch)))

    def test_growth_keeps_human_acceptance_and_never_turns_rejection_into_an_override(self):
        parent,pages=self.historical_portal(max_pages=3,extra_unaccepted=True)
        relation=self.store.one("SELECT r.id FROM relations r JOIN sites s ON s.id=r.site_id WHERE s.identity_key='https://client-0-0-0.example'")
        self.assertIsNotNone(relation)
        self.store.review(relation['id'],'accepted','Contexte explicitement retenu')
        accepted_rows=self.store.rows('SELECT * FROM reviews')
        accepted_batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        accepted,collector=self.run_growth_fixture(accepted_batch,pages)
        source=accepted['growth']['source_selection'][0]
        self.assertEqual(source['basis'],'human_accepted_relation')
        self.assertFalse(source['automatic_eligible'])
        self.assertTrue(source['eligible'])
        self.assertEqual(accepted['growth']['seeded_known_projects'],0)
        self.assertNotIn('https://unaccepted-client.example/',collector.calls)
        self.assertNotIn('https://www.codeur.com/projects',collector.calls)
        self.assertFalse(any('/realisations/client-1/' in url or '/realisations/client-2/' in url for url in collector.calls))
        self.assertTrue(all(row['url']=='https://client-0-0-0.example/' or row['state']=='skipped'
                            for row in self.store.rows("SELECT url,state FROM tasks WHERE batch_id=? AND kind='client'",(accepted_batch,))))
        self.assertEqual(self.store.rows('SELECT * FROM reviews'),accepted_rows)
        self.store.review(relation['id'],'rejected','Choix ultérieur du propriétaire')
        rejected_rows=self.store.rows('SELECT * FROM reviews')
        rejected_batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        rejected,collector=self.run_growth_fixture(rejected_batch,pages)
        self.assertEqual(collector.calls,[])
        self.assertFalse(rejected['growth']['source_selection'][0]['eligible'])
        self.assertEqual(self.store.rows('SELECT * FROM reviews'),rejected_rows)

    def test_growth_skips_only_unobserved_pending_work_from_old_excluded_source(self):
        from wp_public_triage.growth import EXCLUDED_SOURCE_REASON
        parent,pages=self.historical_portal()
        old={'selection':'agency_candidate','selector_version':'historical-fixture','reason':'historical','evidence':{}}
        with patch('wp_public_triage.pipeline.discovery_selection',return_value='agency_candidate'), \
                patch('wp_public_triage.growth.discovery_assessment',return_value=old):
            batch=create_growth(self.store,parent,entry_policy='proven_reference_urls')
        config=self.store.batch(batch)['config']
        self.assertTrue(self.store.rows("SELECT id FROM tasks WHERE batch_id=? AND state='pending'",(batch,)))
        before={table:self.store.rows('SELECT * FROM '+table) for table in ('observations','claims','reviews')}
        result,collector=self.run_growth_fixture(batch,pages)
        self.assertEqual(collector.calls,[])
        tasks=self.store.rows('SELECT * FROM tasks WHERE batch_id=?',(batch,))
        self.assertTrue(all(t['state']=='skipped' and t['error']==EXCLUDED_SOURCE_REASON for t in tasks))
        self.assertEqual(self.store.batch(batch)['config'],config)
        for table,rows in before.items():
            self.assertEqual(self.store.rows('SELECT * FROM '+table),rows)

    def test_reaches_more_than_twelve_projects_with_original_edges_and_no_api(self):
        pages = self.pages(projects=16)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        original = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (parent,))
        batch = create_growth(self.store, parent)
        config = self.store.batch(batch)["config"]
        self.assertEqual({key: config[key] for key in GROWTH_LIMITS}, GROWTH_LIMITS)
        self.assertEqual(config["cache_max_age_hours"], GROWTH_CACHE_HOURS)
        api = self.store.api_totals()
        collector = FakeCollector(pages)
        with patch("wp_public_triage.pipeline.discover_agencies", side_effect=AssertionError("No search API in growth")):
            result = run_growth(self.store, batch, collector=collector, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(result["growth"]["candidate_sites"], 16)
        self.assertEqual(result["growth"]["new_candidate_sites"], 16)
        self.assertEqual(result["growth"]["observed_client_sites"], 16)
        self.assertEqual(result["growth"]["wordpress_detected_sites"], 8)
        self.assertEqual(result["growth"]["wordpress_probable_sites"], 4)
        self.assertEqual(self.store.api_totals(), api)
        self.assertTrue(collector.calls[0].startswith(AGENCY_A + "realisations/client-"))
        self.assertNotIn(AGENCY_A, collector.calls)
        self.assertNotIn(AGENCY_A + "realisations/", collector.calls)
        self.assertEqual(len([row for row in self.observations(batch) if row["kind"] == "project"]), 16)
        copied = self.store.one("SELECT * FROM discoveries WHERE batch_id=?", (batch,))
        for name in ("url", "source", "query", "observed_at", "data_json", "api_call_id"):
            self.assertEqual(copied[name], original[name])
        source = self.store.one("SELECT o.id,t.id AS task_id,o.observed_at FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.kind='portfolio'", (parent,))
        edges = self.store.rows("SELECT e.* FROM task_edges e JOIN tasks t ON t.id=e.task_id WHERE t.batch_id=? AND t.kind='project'", (batch,))
        original_edges = [edge for edge in edges if edge["parent_task_id"] == source["task_id"]]
        self.assertEqual(len(original_edges), 16)
        evidence = json.loads(original_edges[0]["evidence_json"])
        self.assertEqual(evidence["observation_id"], source["id"])
        self.assertEqual(evidence["source_batch_id"], parent)
        self.assertEqual(evidence["source_observed_at"], source["observed_at"])
        self.assertTrue(evidence["href"])
        self.assertTrue(evidence["context"])

    def test_global_client_site_limit_keeps_proofs_from_multiple_agencies(self):
        agencies = (AGENCY_A, AGENCY_B)
        pages = self.pages(agencies, projects=25)
        parent = self.parent(agencies, max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(batch, pages)
        self.assertEqual(result["growth"]["candidate_sites"], 50)
        self.assertEqual(result["growth"]["observed_client_sites"], 40)
        self.assertEqual(result["growth"]["client_tasks_deferred_by_limit"], 10)
        self.assertEqual(result["batch"]["state"], "complete")
        client_calls = [url for url in collector.calls if url.startswith("https://client-")]
        self.assertEqual(len(client_calls), 40)
        skipped = self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='client' AND state='skipped'", (batch,))
        self.assertEqual(len(skipped), 10)
        self.assertTrue(all(row["error"] == CLIENT_LIMIT_REASON for row in skipped))
        self.assertEqual(len(self.store.rows("SELECT * FROM reviews")), 0)
        self.assertEqual(len(self.store.rows("SELECT DISTINCT r.site_id FROM relations r JOIN claims c ON c.relation_id=r.id WHERE r.site_id IS NOT NULL")), 50)

    def test_resume_reuses_batch_observations_claims_and_human_reviews(self):
        pages = self.pages(projects=14)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, first = self.run_growth_fixture(batch, pages, stop_after=3)
        self.assertEqual(result["batch"]["state"], "paused")
        self.assertEqual(len(self.observations(batch)), 3)
        relation = self.store.one("SELECT id FROM relations WHERE site_id IS NOT NULL")
        self.store.review(relation["id"], "rejected", "Exclusion conservée du propriétaire")
        reviewed = self.store.rows("SELECT * FROM reviews")
        result, second = self.run_growth_fixture(batch, pages)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(set(first.calls) & set(second.calls), set())
        self.assertEqual(self.store.rows("SELECT * FROM reviews"), reviewed)
        before = {table: len(self.store.rows("SELECT * FROM " + table)) for table in ("batches", "observations", "claims", "task_edges", "technical_analyses")}
        _, third = self.run_growth_fixture(batch, {})
        self.assertEqual(third.calls, [])
        self.assertEqual({table: len(self.store.rows("SELECT * FROM " + table)) for table in before}, before)
        self.assertEqual(latest_growth(self.store, parent), batch)

    def test_later_batch_reuses_multiple_origins_and_preserves_site_identity(self):
        pages = self.pages(projects=14)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        first = create_growth(self.store, parent)
        self.run_growth_fixture(first, pages)
        self.assertEqual(len(self.store.rows("SELECT * FROM relations WHERE site_id IS NOT NULL")), 14)
        second = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(second, {})
        self.assertEqual(collector.calls, [])
        self.assertEqual(result["growth"]["new_candidate_sites"], 0)
        self.assertEqual(result["growth"]["known_candidate_sites"], 0)
        self.assertEqual(result["growth"]["observed_client_sites"], 0)
        self.assertEqual(result["growth"]["new_wordpress_detected_sites"], 0)
        self.assertEqual(latest_growth(self.store, parent), second)
        self.assertEqual(len(self.store.rows("SELECT * FROM relations WHERE site_id IS NOT NULL")), 14)
        self.assertEqual(len(self.store.rows("SELECT * FROM claims WHERE relation_id IN (SELECT id FROM relations WHERE site_id IS NOT NULL)")), 14)

    def test_refusal_within_seven_days_is_reused_without_new_get_or_date(self):
        parent = self.parent()
        fetched = (datetime.now(timezone.utc) - timedelta(hours=75)).isoformat()
        refusal = html_page(AGENCY_A, "", status=403, error="Refus HTTP 403", fetched_at=fetched)
        self.run_parent(parent, {AGENCY_A: refusal})
        batch = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(batch, {})
        self.assertEqual(collector.calls, [])
        self.assertEqual(result["growth"]["observed_client_sites"], 0)
        observation = self.observations(batch)[0]
        self.assertEqual(observation["observed_at"], fetched)
        page = json.loads(observation["page_json"])
        self.assertTrue(page["reused_observation_id"])
        self.assertEqual(page["error"], "Refus HTTP 403")

    def test_three_day_old_pages_are_reused_without_redating_or_affecting_extension_defaults(self):
        pages = self.pages(projects=2)
        fetched = (datetime.now(timezone.utc) - timedelta(hours=71)).isoformat()
        for page in pages.values():
            page["fetched_at"] = fetched
        parent = self.parent()
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(batch, {})
        self.assertEqual(collector.calls, [])
        self.assertEqual(result["growth"]["observed_client_sites"], 0)
        self.assertTrue(all(row["observed_at"] == fetched for row in self.observations(batch)))
        self.assertEqual(self.store.batch(parent)["config"]["cache_max_age_hours"], 24)

    def test_seven_day_cache_does_not_reuse_expired_collection(self):
        parent = self.parent()
        fetched = (datetime.now(timezone.utc) - timedelta(hours=169)).isoformat()
        old_page = html_page(AGENCY_A, '<h1>Agence</h1>', fetched_at=fetched)
        self.run_parent(parent, {AGENCY_A: old_page})
        batch = create_growth(self.store, parent)
        fresh = html_page(AGENCY_A, '<h1>Agence</h1>', fetched_at=now())
        _, collector = self.run_growth_fixture(batch, {AGENCY_A: fresh})
        self.assertEqual(collector.calls, [AGENCY_A])
        self.assertEqual(self.observations(parent)[0]["observed_at"], fetched)
        self.assertNotIn("reused_observation_id", json.loads(self.observations(batch)[0]["page_json"]))

    def test_partial_parent_does_not_invent_project_provenance(self):
        pages = self.pages(projects=3)
        pages[AGENCY_A + "realisations/"]["truncated"] = True
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        self.assertEqual(self.store.batch(batch)["config"]["growth_seeded_projects"], 0)
        self.assertEqual(self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='project'", (batch,)), [])

    def test_client_and_browser_observations_never_seed_an_agency_portfolio(self):
        from wp_public_triage.growth import _current_extraction
        pages = self.pages(projects=0)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        agency = self.store.one("SELECT id FROM organizations")["id"]
        source_batch = self.store.create_batch(configuration(), source="path_check")
        for kind in ("site_page", "front_asset", "browser", "client"):
            source = AGENCY_A + kind + "/"
            target = AGENCY_A + "realisations/" + kind + "/"
            with self.store.transaction():
                task = self.store.enqueue(source_batch, agency, source, kind)
                extraction = {"extractor_version": EXTRACTOR_VERSION, "coverage": {}, "internal_links": [
                    {"url": target, "fetch_url": target, "role": "project", "anchor": "Réalisation WordPress", "href": target}]}
                page = html_page(source, '<h1>Client</h1><a href="%s">Réalisation WordPress</a>' % target, fetched_at=now())
                self.store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (task,))
                self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                      (task, now(), dumps(page), dumps(extraction), (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()))
            row = self.store.one("SELECT o.*,t.kind FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.id=?", (task,))
            self.assertIsNone(_current_extraction(row, "Lyon"))
        batch = create_growth(self.store, parent, entry_policy="proven_reference_urls")
        self.assertEqual(self.store.batch(batch)["config"]["growth_seeded_projects"], 0)
        self.assertEqual(self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='project'", (batch,)), [])
        result, collector = self.run_growth_fixture(batch, {})
        self.assertEqual(collector.calls, [])

    def test_tracking_only_variant_is_skipped_with_source_proof_and_without_fake_observation(self):
        from wp_public_triage.growth import TRACKING_PAGE_REASON
        pages = self.pages(projects=1)
        canonical = AGENCY_A + "realisations/client-0/"
        variant = canonical + "?gad_campaignid=123&utm_source=fixture"
        pages[canonical]["text"] += '<a href="%s">Autre réalisation WordPress</a>' % variant
        parent = self.parent(max_pages_per_agency=3)
        self.run_parent(parent, pages)
        source = self.store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?", (parent, canonical))
        batch = create_growth(self.store, parent, entry_policy="proven_reference_urls")
        result, collector = self.run_growth_fixture(batch, {})
        self.assertNotIn(variant, collector.calls)
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=? AND url=?", (batch, variant))
        self.assertEqual(task["state"], "skipped")
        self.assertEqual(task["error"], TRACKING_PAGE_REASON)
        self.assertIsNone(self.store.one("SELECT id FROM observations WHERE task_id=?", (task["id"],)))
        edges = self.store.rows("SELECT evidence_json FROM task_edges WHERE task_id=?", (task["id"],))
        evidence = [json.loads(e["evidence_json"]) for e in edges]
        self.assertTrue(any(e.get("href") == variant for e in evidence))
        coverage = next(e["covered_source"] for e in evidence if e.get("kind") == "tracking_variant_omitted")
        self.assertEqual(coverage["observation_id"], source["id"])
        self.assertEqual(coverage["url"], canonical)
        _, resumed = self.run_growth_fixture(batch, {})
        self.assertEqual(resumed.calls, [])

    def test_tracking_omission_does_not_apply_to_functional_query_failure_or_expired_source(self):
        from wp_public_triage.growth import _tracking_covered_source
        pages = self.pages(projects=1)
        parent = self.parent()
        self.run_parent(parent, pages)
        agency = self.store.one("SELECT id FROM organizations")["id"]
        canonical = AGENCY_A + "realisations/client-0/"
        self.assertIsNotNone(_tracking_covered_source(self.store, agency, canonical + "?gclid=fixture"))
        for query in ("?page=2", "?utm_source=fixture&page=2", "?lang=en", ""):
            self.assertIsNone(_tracking_covered_source(self.store, agency, canonical + query))
        self.assertIsNone(_tracking_covered_source(self.store, agency, "https://other.example/realisations/client-0/?gclid=fixture"))
        task = self.store.one("SELECT t.id,o.id observation_id,o.page_json FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=? AND t.url=?", (parent, canonical))
        page = json.loads(task["page_json"])
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at=? WHERE id=?", ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), task["observation_id"]))
        self.assertIsNone(_tracking_covered_source(self.store, agency, canonical + "?gclid=fixture"))
        with self.store.transaction():
            page["status"] = 403
            self.store.db.execute("UPDATE observations SET raw_expires_at=?,page_json=? WHERE id=?", ((datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), dumps(page), task["observation_id"]))
        self.assertIsNone(_tracking_covered_source(self.store, agency, canonical + "?gclid=fixture"))

    def test_unvisited_reference_from_another_batch_keeps_its_actual_origin(self):
        pages = self.pages(projects=1)
        first_project = AGENCY_A + "realisations/client-0/"
        extra_project = AGENCY_A + "realisations/another-client/"
        extra_client = "https://another-client.example/"
        pages[first_project]["text"] += '<a href="%s">Autre projet client</a>' % extra_project
        pages[extra_project] = html_page(extra_project, '<h1>Autre Maison</h1><article><h2>Autre Maison</h2><a href="%s">Visiter le site</a></article>' % extra_client, fetched_at=now())
        pages[extra_client] = html_page(extra_client, '<h1>Autre Maison</h1>', fetched_at=now())
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        first = create_growth(self.store, parent)
        self.run_growth_fixture(first, pages, stop_after=1)
        source = self.store.one("SELECT o.id,t.id AS task_id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=? AND t.url=?", (first, first_project))
        second = create_growth(self.store, parent)
        target = self.store.one("SELECT id,depth FROM tasks WHERE batch_id=? AND url=?", (second, extra_project))
        self.assertIsNotNone(target)
        self.assertEqual(target["depth"], 3)
        edge = self.store.one("SELECT * FROM task_edges WHERE task_id=? AND parent_task_id=?", (target["id"], source["task_id"]))
        self.assertEqual(json.loads(edge["evidence_json"])["source_batch_id"], first)
        self.assertEqual(json.loads(edge["evidence_json"])["observation_id"], source["id"])
        result, collector = self.run_growth_fixture(second, pages)
        self.assertIn(extra_project, collector.calls)
        self.assertNotIn(first_project, collector.calls)
        self.assertEqual(result["growth"]["candidate_sites"], 2)

    def test_wordpress_project_priority_ignores_agency_hostname_and_skips_team_assets(self):
        self.assertFalse(_wordpress_link({"anchor": "Agence WordPress"}, "https://agency.example/realisations/prestashop/store/"))
        self.assertFalse(_wordpress_link({"anchor": "Maison Acme"}, "https://wordpress-agency.example/realisations/acme/"))
        self.assertFalse(_resource_page("https://agency.example/realisations/team/"))
        self.assertTrue(_resource_page("https://agency.example/equipage/marie/"))
        pages = self.pages(projects=0)
        wp_project = AGENCY_A + "realisations/z-wordpress/"
        other = AGENCY_A + "realisations/a-other/"
        team = AGENCY_A + "equipage/marie/"
        image = AGENCY_A + "wp-content/uploads/work.jpg"
        pages[AGENCY_A + "realisations/"]["text"] += ''.join('<a href="%s">%s</a>' % pair for pair in [(other, "Autre projet"), (wp_project, "Réalisation WordPress"), (team, "Marie"), (image, "Illustration")])
        pages[wp_project] = html_page(wp_project, '<h1>Maison WP</h1>', fetched_at=now())
        pages[other] = html_page(other, '<h1>Autre Maison</h1>', fetched_at=now())
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(batch, pages)
        self.assertEqual(collector.calls[:2], [wp_project, other])
        self.assertNotIn(team, collector.calls)
        self.assertNotIn(image, collector.calls)
        self.assertEqual(result["growth"]["observed_client_sites"], 0)

    def test_known_clients_at_start_of_large_portfolio_do_not_hide_new_targets(self):
        pages = self.pages(projects=1, clients_per_project=45)
        parent = self.parent(max_clients_per_agency=40)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, collector = self.run_growth_fixture(batch, pages)
        self.assertEqual(len(collector.calls), 5)
        self.assertTrue(all(url.startswith("https://client-0-0-") for url in collector.calls))
        self.assertEqual(result["growth"]["observed_client_sites"], 5)
        self.assertEqual(result["growth"]["newly_observed_client_sites"], 5)
        self.assertEqual(len(self.store.rows("SELECT * FROM relations WHERE site_id IS NOT NULL")), 45)

    def test_new_policy_is_opt_in_and_old_growth_batch_remains_resumable(self):
        pages = self.pages(projects=1)
        parent = self.parent()
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        self.config(batch, growth_skip_observed_clients=False)
        result, collector = self.run_growth_fixture(batch, {})
        self.assertEqual(collector.calls, [])
        self.assertEqual(result["growth"]["observed_client_sites"], 1)

    def test_explicit_proven_entry_keeps_deep_source_and_resumes_without_resetting_old_lots(self):
        pages = self.pages(projects=1)
        first = AGENCY_A + "realisations/client-0/"
        deep = AGENCY_A + "realisations/deep/"
        leaf = AGENCY_A + "realisations/deeper-wordpress/"
        client = "https://deep-client.example/"
        pages[first]["text"] += '<a href="%s">Autre projet</a>' % deep
        pages[deep] = html_page(deep, '<h1>Un projet</h1><a href="%s">Projet WordPress suivant</a>' % leaf, fetched_at=now())
        pages[leaf] = html_page(leaf, '<h1>Maison Profonde</h1><a href="%s">Visiter le site</a>' % client, fetched_at=now())
        pages[client] = html_page(client, '<meta name="generator" content="WordPress 6.7">', fetched_at=now())
        parent = self.parent(max_depth=3, max_pages_per_agency=10)
        self.run_parent(parent, pages)
        source = self.store.one("SELECT t.id,t.depth,o.id AS observation_id,o.observed_at FROM tasks t JOIN observations o ON o.task_id=t.id WHERE t.batch_id=? AND t.url=?", (parent, deep))
        self.assertEqual(source["depth"], 3)
        ordinary = create_growth(self.store, parent)
        self.assertIsNone(self.store.one("SELECT id FROM tasks WHERE batch_id=? AND url=?", (ordinary, leaf)))
        self.run_growth_fixture(ordinary, {})
        batch = create_growth(self.store, parent, entry_policy="proven_reference_urls")
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=? AND url=?", (batch, leaf))
        self.assertEqual(task["depth"], 0)
        edge = self.store.one("SELECT * FROM task_edges WHERE task_id=?", (task["id"],))
        evidence = json.loads(edge["evidence_json"])
        self.assertEqual(edge["parent_task_id"], source["id"])
        self.assertEqual(evidence["source_observation_id"], source["observation_id"])
        self.assertEqual(evidence["source_batch_id"], parent)
        self.assertEqual(evidence["source_depth"], 3)
        self.assertEqual(evidence["source_observed_at"], source["observed_at"])
        self.assertEqual(self.store.batch(ordinary)["config"]["entry_policy"], "inherited_agency_depth")
        result, before = self.run_growth_fixture(batch, pages, stop_after=1)
        self.assertEqual(result["batch"]["state"], "paused")
        result, after = self.run_growth_fixture(batch, pages)
        self.assertEqual(result["batch"]["state"], "complete")
        self.assertEqual(before.calls.count(leaf) + after.calls.count(leaf), 1)
        self.assertEqual(result["growth"]["observed_client_sites"], 1)
        self.assertEqual(self.store.batch(batch)["config"]["entry_policy"], "proven_reference_urls")
        self.assertEqual(self.store.one("SELECT depth FROM tasks WHERE id=?", (source["id"],))["depth"], 3)

    def test_unknown_entry_policy_cannot_allocate_a_new_batch(self):
        parent = self.parent()
        for value in ("unbounded", None, True, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                create_growth(self.store, parent, entry_policy=value)
        self.assertEqual(len(self.store.rows("SELECT * FROM batches")), 1)

    def test_stop_at_client_quota_keeps_work_and_resume_cannot_allocate_new_visits(self):
        pages = self.pages(projects=4)
        # The parent preserves all links but does not visit the clients.
        parent = self.parent(max_clients_per_agency=0)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent, completion_policy="stop_at_client_quota")
        self.config(batch, max_clients_per_batch=2)
        result, first = self.run_growth_fixture(batch, pages)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(result["growth"]["observed_client_sites"], 2)
        self.assertIn("Quota de 2", result["limit_reason"])
        self.assertTrue(all(url.startswith("https://client-") for url in first.calls))
        self.assertTrue(self.store.one("SELECT id FROM tasks WHERE batch_id=? AND state='pending'", (batch,)))
        before = {table: self.store.rows("SELECT * FROM " + table) for table in ("observations", "http_calls", "claims", "task_edges")}
        again, resumed = self.run_growth_fixture(batch, {})
        self.assertEqual(again["batch"]["state"], "limited")
        self.assertEqual(again["limit_reason"], result["limit_reason"])
        self.assertEqual(resumed.calls, [])
        for table, rows in before.items():
            self.assertEqual(self.store.rows("SELECT * FROM " + table), rows)
        self.assertEqual(self.store.batch(parent)["config"].get("completion_policy"), None)

    def test_quota_counts_a_refusal_and_old_lots_keep_collect_backlog(self):
        pages = self.pages(projects=3)
        parent = self.parent(max_clients_per_agency=0)
        self.run_parent(parent, pages)
        denied = "https://client-0-0-0.example/"
        pages[denied] = html_page(denied, "", status=403, error="Refus HTTP 403", fetched_at=now())
        batch = create_growth(self.store, parent, completion_policy="stop_at_client_quota")
        self.config(batch, max_clients_per_batch=1)
        result, collector = self.run_growth_fixture(batch, pages)
        self.assertEqual(collector.calls, [denied])
        self.assertEqual(result["growth"]["observed_client_sites"], 1)
        self.assertEqual(result["growth"]["wordpress_detected_sites"], 0)
        self.assertEqual(result["batch"]["state"], "limited")
        other = create_growth(self.store, parent)
        self.assertEqual(self.store.batch(other)["config"]["completion_policy"], "collect_backlog")
        self.assertNotIn("growth_limit_reason", self.store.batch(other)["config"])

    def test_unknown_completion_policy_cannot_allocate_new_budget(self):
        parent = self.parent()
        for value in ("until_infinity", None, True, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                create_growth(self.store, parent, completion_policy=value)
        self.assertEqual(len(self.store.rows("SELECT * FROM batches")), 1)

    def test_explicit_smaller_quota_is_fixed_at_creation_without_changing_parent(self):
        pages = self.pages(projects=3)
        parent = self.parent(max_clients_per_agency=0)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent, completion_policy="stop_at_client_quota", client_quota=2)
        self.assertEqual(self.store.batch(batch)["config"]["max_clients_per_batch"], 2)
        self.assertEqual(len(self.store.batch(batch)["config"]["growth_backlog_sites"]), 2)
        result, collector = self.run_growth_fixture(batch, pages)
        self.assertEqual(len(collector.calls), 2)
        self.assertEqual(result["growth"]["observed_client_sites"], 2)
        self.assertEqual(result["growth"]["limits"]["max_clients_per_batch"], 2)
        self.assertIn("Quota de 2", result["limit_reason"])
        self.assertEqual(self.store.batch(parent)["config"].get("max_clients_per_batch"), None)
        again, no_calls = self.run_growth_fixture(batch, {})
        self.assertEqual(no_calls.calls, [])
        self.assertEqual(again["growth"]["limits"]["max_clients_per_batch"], 2)
        before = len(self.store.rows("SELECT * FROM batches"))
        for value in (0, -1, 41, True, None, "2", 2.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                create_growth(self.store, parent, client_quota=value)
            self.assertEqual(len(self.store.rows("SELECT * FROM batches")), before)

    def test_several_urls_of_one_site_do_not_inflate_cms_or_hide_conflicts(self):
        pages = self.pages(projects=1)
        project = AGENCY_A + "realisations/client-0/"
        client = "https://client-0-0-0.example/"
        alternate = client + "contact/"
        pages[project]["text"] = pages[project]["text"].replace('</article>', '<a href="%s">Voir le site</a></article>' % alternate)
        pages[alternate] = html_page(alternate, '<meta name="generator" content="Drupal 10"><h1>Contact</h1>', fetched_at=now())
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        result, _ = self.run_growth_fixture(batch, pages)
        self.assertEqual(result["growth"]["candidate_sites"], 1)
        self.assertEqual(result["growth"]["observed_client_sites"], 1)
        self.assertEqual(result["growth"]["wordpress_detected_sites"], 0)
        self.assertEqual(result["growth"]["wordpress_probable_sites"], 0)

    def test_project_and_page_budgets_and_collector_bounds_are_applied(self):
        pages = self.pages(projects=35)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        collector = FakeCollector(pages)
        bounds = []
        def bounded(url, **options):
            bounds.append(options)
            return collector(url, **options)
        result = run_growth(self.store, batch, collector=bounded, progress=lambda _: None)
        projects = self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind='project' AND state!='skipped'", (batch,))
        self.assertEqual(len(projects), 30)
        self.assertEqual(result["growth"]["candidate_sites"], 30)
        self.assertLessEqual(len(self.store.rows("SELECT * FROM tasks WHERE batch_id=? AND kind!='client' AND state!='skipped'", (batch,))), 50)
        self.assertTrue(all(row["depth"] <= 3 for row in projects))
        self.assertTrue(all(0 < options["seconds"] <= 30 for options in bounds))
        self.assertTrue(all(0 < options["max_requests"] <= 18 for options in bounds))
        self.assertTrue(all(callable(options["before_request"]) for options in bounds))

    def test_global_get_and_elapsed_limits_survive_reprise(self):
        pages = self.pages(projects=2)
        parent = self.parent(max_pages_per_agency=2)
        self.run_parent(parent, pages)
        batch = create_growth(self.store, parent)
        self.config(batch, max_gets=1)
        def collector(url, **options):
            # Same persistent reservation used by the subprocess collector,
            # without artificial host sleeps in a deterministic local fixture.
            task = self.store.one("SELECT id FROM tasks WHERE batch_id=? AND state='running'", (batch,))
            with self.store.transaction():
                self.store.db.execute("INSERT INTO http_calls(batch_id,task_id,url,reserved_at) VALUES (?,?,?,?)", (batch, task["id"], url, now()))
            return deepcopy(pages[url])
        result = run_growth(self.store, batch, collector=collector, progress=lambda _: None)
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(len(self.store.rows("SELECT * FROM http_calls WHERE batch_id=?", (batch,))), 1)
        result, no_more = self.run_growth_fixture(batch, {})
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(no_more.calls, [])
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET elapsed_seconds=900 WHERE id=?", (batch,))
        result, no_time = self.run_growth_fixture(batch, {})
        self.assertEqual(result["batch"]["state"], "limited")
        self.assertEqual(no_time.calls, [])
        self.assertGreaterEqual(self.store.batch(batch)["elapsed_seconds"], 900)

    def test_invalid_parent_and_corrupted_limits_fail_without_new_budget(self):
        parent = self.parent()
        self.assertIsNone(latest_growth(self.store, parent))
        batch = create_growth(self.store, parent)
        for key, value in (("max_gets", 501), ("max_clients_per_batch", 41), ("task_seconds", True), ("cache_max_age_hours", 0)):
            with self.subTest(key=key):
                previous = self.store.batch(batch)["config"][key]
                self.config(batch, **{key: value})
                with self.assertRaises(ValueError):
                    self.run_growth_fixture(batch, {})
                self.config(batch, **{key: previous})
        with self.assertRaises(ValueError):
            self.run_growth_fixture(parent, {})
        for value in (0, -1, True, "1"):
            with self.assertRaises(ValueError):
                self.run_growth_fixture(batch, {}, stop_after=value)
        empty = self.store.create_batch(configuration(), source="import")
        business = self.store.create_batch({**configuration(), "channel": "business"}, source="business")
        for unsupported in (empty, business):
            before = len(self.store.rows("SELECT * FROM batches"))
            with self.assertRaises(ValueError):
                create_growth(self.store, unsupported)
            self.assertEqual(len(self.store.rows("SELECT * FROM batches")), before)
        self.assertEqual(self.store.api_totals()["calls"], 0)


if __name__ == "__main__":
    unittest.main()
