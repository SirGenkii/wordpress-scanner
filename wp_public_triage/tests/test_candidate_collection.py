"""Attribution, preuves, refus humains et reprise ; réseau réel interdit."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.candidate_collection import (
    LIMITS, candidate_selection, create_plan, main, report, run_plan,
)
from wp_public_triage.pipeline import configuration, record_page
from wp_public_triage.storage import BudgetExceeded, Store, dumps, now


def page(url, text, **changes):
    return {"requested_url": url, "final_url": url, "profile": "direct", "status": 200,
            "text": text, "content_type": "text/html; charset=utf-8", "fetched_at": now(),
            "sha256": hashlib.sha256(text.encode()).hexdigest(), "redirects": [],
            "truncated": False, "compressed": False, **changes}


class CandidateCollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No real network"))
        network.start()
        self.addCleanup(network.stop)
        self.sequence = 0

    def reference(self, target=None, *, agency_url=None):
        self.sequence += 1
        target = target or f"https://client-{self.sequence}.example/visite?lang=fr#projet"
        agency_url = agency_url or f"https://agency-{self.sequence}.example/"
        batch = self.store.create_batch({**configuration(), "max_clients_per_agency": 0, "max_depth": 0}, source="import")
        with self.store.transaction():
            agency = self.store.agency(agency_url, "Agence originale")
            task = self.store.enqueue(batch, agency, agency_url + "projet/", "project")
        source = page(agency_url + "projet/", '<h1>Entreprise de fixture</h1><article><h2>Maison Acme</h2>'
                      + '<p>Création du site vitrine.</p><a href="' + target + '">Visiter le site</a></article>')
        oid = record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), source)
        row = self.store.one("SELECT c.*,r.site_id,r.agency_id FROM claims c JOIN relations r ON r.id=c.relation_id WHERE c.observation_id=?", (oid,))
        self.assertIsNotNone(row, "Fixture must produce a real claim through record_page")
        row.update(parent_task_id=task, parent_batch_id=batch, source=source)
        return row

    def collect(self, calls, *, reserve=False):
        def collector(url, *, seconds, max_requests, before_request):
            self.assertLessEqual(seconds, 20)
            self.assertLessEqual(max_requests, 18)
            calls.append(url)
            if reserve:
                before_request(url)
            return page(url, '<meta name="generator" content="WordPress 6.7"><h1>Entreprise locale</h1>'
                        '<p>Nos prestations et coordonnées sont disponibles ici.</p>')
        return collector

    def change_claim(self, row, **changes):
        data = {**json.loads(row["data_json"]), **changes}
        self.store.db.execute("UPDATE claims SET data_json=? WHERE id=?", (dumps(data), row["id"]))
        self.store.db.commit()

    def test_real_pipeline_preserves_agency_exact_claim_source_and_qualifies_client(self):
        first = self.reference()
        plan_id = create_plan(self.store, [first["site_id"]])
        frozen = report(self.store, plan_id)["plan"]
        seed = frozen["selections"][0]
        self.assertEqual(seed["claim_id"], first["id"])
        self.assertEqual(seed["agency_id"], first["agency_id"])
        self.assertEqual(seed["source_sha256"], first["source"]["sha256"])
        self.assertEqual(seed["url_exact"], json.loads(first["data_json"])["url"])
        self.assertIn("#projet", seed["url_exact"])
        self.assertNotIn("#", seed["url"])
        calls = []
        result = run_plan(self.store, plan_id, collector=self.collect(calls), progress=lambda _: None)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(calls, [seed["url"]])
        child = result["children"][0]["batch_id"]
        batch = self.store.batch(child)
        self.assertEqual(batch["source"], "extension")
        self.assertEqual(batch["config"]["channel"], "candidate_collection")
        self.assertNotIn("growth_policy", batch["config"])
        self.assertEqual({k: batch["config"][k] for k in LIMITS}, LIMITS)
        self.assertFalse(self.store.rows("SELECT * FROM discoveries WHERE batch_id=?", (child,)))
        task = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (child,))
        self.assertEqual(task["kind"], "client")
        self.assertEqual(task["agency_id"], first["agency_id"])
        edge = self.store.one("SELECT * FROM task_edges WHERE task_id=?", (task["id"],))
        self.assertEqual(edge["parent_task_id"], first["parent_task_id"])
        evidence = json.loads(edge["evidence_json"])
        for key, value in json.loads(first["data_json"]).items():
            self.assertEqual(evidence[key], value)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM relations")["n"], 1)
        cms = self.store.one("SELECT a.result_json FROM technical_analyses a JOIN observations o ON o.id=a.observation_id WHERE o.task_id=?", (task["id"],))
        self.assertEqual(json.loads(cms["result_json"])["cms"]["name"], "WordPress")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM front_analyses")["n"], 1)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(create_plan(self.store, [first["site_id"]]), plan_id)
        self.assertEqual(run_plan(self.store, plan_id, collector=lambda *a, **k: self.fail("Repeated collection")), result)

    def test_invalid_selections_are_atomic_and_csv_like_input_is_not_authoritative(self):
        row = self.reference()
        for values in ([], [True], [0], ["1"], [999], {"site_id": row["site_id"]}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                create_plan(self.store, values)
        with self.assertRaises(ValueError):
            create_plan(self.store, [row["site_id"]], limit=501)
        self.assertFalse(self.store.rows("SELECT * FROM metadata WHERE key LIKE 'candidate_collection:%'"))

    def test_ambiguous_partial_excluded_and_rejected_claims_are_not_admitted(self):
        for changes in ({"state": "ambiguous"}, {"partial_source": True}, {"url": None},
                        {"source_observed_at": "2000-01-01T00:00:00+00:00"},
                        {"source_url": "https://unrelated.example/"},
                        {"fetch_url": "https://unrelated.example/"}):
            row = self.reference()
            self.change_claim(row, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                create_plan(self.store, [row["site_id"]])
        excluded = self.reference()
        history = self.store.one("SELECT id FROM extraction_history WHERE observation_id=?", (excluded["observation_id"],))
        self.store.db.execute("INSERT INTO claim_assessments(claim_id,analysis_id,state,reason,assessed_at) VALUES (?,?,?,?,?)",
                              (excluded["id"], history["id"], "excluded", "fixture", now()))
        self.store.db.commit()
        with self.assertRaises(ValueError):
            create_plan(self.store, [excluded["site_id"]])
        rejected = self.reference()
        self.store.review(rejected["relation_id"], "rejected", "Exclusion humaine")
        self.assertEqual(candidate_selection(self.store, [rejected["site_id"]])["excluded"][0]["reason"], "human_rejected")
        self.store.review(rejected["relation_id"], "accepted", "Nouvelle décision explicite")
        self.assertTrue(create_plan(self.store, [rejected["site_id"]]))

    def test_sources_require_matching_hash_date_complete_retained_html(self):
        for changes in ({"sha256": "0" * 64}, {"truncated": True}, {"compressed": True},
                        {"status": 403}, {"raw_expired": True},
                        {"fetched_at": "2000-01-01T00:00:00+00:00"}):
            row = self.reference()
            source = {**row["source"], **changes}
            self.store.db.execute("UPDATE observations SET page_json=? WHERE id=?", (dumps(source), row["observation_id"]))
            self.store.db.commit()
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                create_plan(self.store, [row["site_id"]])
        expired = self.reference()
        self.store.db.execute("UPDATE observations SET raw_expires_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00", expired["observation_id"]))
        self.store.db.commit()
        with self.assertRaises(ValueError):
            create_plan(self.store, [expired["site_id"]])

    def test_two_agencies_same_origin_and_proven_aliases_are_collected_once(self):
        first = self.reference("http://shared.example/")
        self.reference("http://shared.example/another/", agency_url="https://other-agency.example/")
        alias = self.reference("https://www.shared.example/")
        near = self.reference("https://shared-neighbour.example/")
        self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)",
                              (first["site_id"], first["observation_id"], "http://shared.example/", "https://www.shared.example/", 301))
        self.store.db.commit()
        plan = create_plan(self.store, [first["site_id"], alias["site_id"], near["site_id"], first["site_id"]])
        self.assertEqual(len(report(self.store, plan)["plan"]["site_ids"]), 2)
        calls = []
        run_plan(self.store, plan, collector=self.collect(calls), progress=lambda _: None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM claims")["n"], 4)

    def test_existing_client_observation_prevents_a_new_collection(self):
        row = self.reference()
        with self.store.transaction():
            task = self.store.enqueue(row["parent_batch_id"], row["agency_id"], json.loads(row["data_json"])["fetch_url"], "client")
        record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), page(json.loads(row["data_json"])["fetch_url"], "Accès refusé", status=403))
        self.assertEqual(candidate_selection(self.store, [row["site_id"]])["excluded"][0]["reason"], "already_observed")
        with self.assertRaises(ValueError):
            create_plan(self.store, [row["site_id"]])

    def test_new_human_rejection_after_freeze_skips_visit_without_changing_evidence(self):
        row = self.reference()
        plan = create_plan(self.store, [row["site_id"]])
        seeds = deepcopy(report(self.store, plan)["plan"]["selections"])
        self.store.review(row["relation_id"], "rejected", "Ne plus visiter")
        result = run_plan(self.store, plan, collector=lambda *a, **k: self.fail("Human exclusion"), progress=lambda _: None)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["summary"]["observations"], 0)
        self.assertEqual(result["plan"]["selections"], seeds)
        self.assertEqual(result["children"][0]["task_states"], {"skipped": 1})

    def test_interruption_reuses_child_get_reservation_attempt_and_global_api_reserve(self):
        row = self.reference()
        self.store.reserve_api(row["parent_batch_id"], "historical", "reservation", "0.1")
        ledger = self.store.rows("SELECT * FROM api_calls")
        plan = create_plan(self.store, [row["site_id"]])
        def interrupt(url, *, before_request, **kwargs):
            before_request(url)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_plan(self.store, plan, collector=interrupt, progress=lambda _: None)
        interrupted = report(self.store, plan)
        child = interrupted["children"][0]["batch_id"]
        config = self.store.batch(child)["config"]
        self.assertEqual(interrupted["state"], "interrupted")
        self.assertEqual(interrupted["summary"]["http_gets"], 1)
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?", (child,))["attempts"], 1)
        result = run_plan(self.store, plan, collector=self.collect([]), progress=lambda _: None)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["children"][0]["batch_id"], child)
        self.assertEqual(self.store.batch(child)["config"], config)
        self.assertEqual(result["summary"]["http_gets"], 1)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls"), ledger)
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?", (child,))["attempts"], 2)

    def test_human_rejection_between_two_tasks_is_honored_inside_one_child(self):
        first, second = self.reference(), self.reference()
        plan = create_plan(self.store, [first["site_id"], second["site_id"]])
        calls = []
        delegate = self.collect(calls)
        def collector(url, **kwargs):
            self.store.review(second["relation_id"], "rejected", "Refus pendant la première visite")
            return delegate(url, **kwargs)
        result = run_plan(self.store, plan, collector=collector, progress=lambda _: None)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["children"][0]["task_states"], {"done": 1, "skipped": 1})

    def test_groups_of_ten_resume_without_replacing_finished_children(self):
        rows = [self.reference() for _ in range(11)]
        ids = [row["site_id"] for row in rows]
        plan = create_plan(self.store, ids)
        self.assertEqual(create_plan(self.store, ids[::-1]), plan)
        calls = []
        first = run_plan(self.store, plan, collector=self.collect(calls), progress=lambda _: None, stop_after_batches=1)
        self.assertEqual(first["state"], "paused")
        self.assertEqual(len(calls), 10)
        original = first["children"][0]["batch_id"]
        complete = run_plan(self.store, plan, collector=self.collect(calls), progress=lambda _: None)
        self.assertEqual(complete["state"], "complete")
        self.assertEqual(len(calls), 11)
        self.assertEqual(complete["children"][0]["batch_id"], original)
        self.assertEqual(len(complete["children"]), 2)

    def test_limited_child_is_terminal_and_subset_cannot_allocate_replacement_quota(self):
        row, another = self.reference(), self.reference()
        plan = create_plan(self.store, [row["site_id"], another["site_id"]])
        def limited(store, child, **kwargs):
            store.db.execute("UPDATE batches SET state='limited',elapsed_seconds=600 WHERE id=?", (child,))
            store.db.commit()
        with patch("wp_public_triage.candidate_collection.run_batch", side_effect=limited) as run:
            result = run_plan(self.store, plan, progress=lambda _: None)
            self.assertEqual(result["state"], "limited")
            self.assertEqual(run_plan(self.store, plan), result)
            self.assertEqual(run.call_count, 1)
        with self.assertRaises(ValueError):
            create_plan(self.store, [row["site_id"]])
        self.assertEqual(result["summary"]["observations"], 0)

    def test_recent_direct_cache_keeps_original_date_hash_and_refusal(self):
        row = self.reference()
        plan = create_plan(self.store, [row["site_id"]])
        # Arrives after the selection: reuse collection cache from a non-client
        # task, without treating the agency's role as a new client relation.
        url = json.loads(row["data_json"])["fetch_url"]
        cached = page(url, "Accès refusé", status=403)
        with self.store.transaction():
            task = self.store.enqueue(row["parent_batch_id"], row["agency_id"], url, "qualification")
        oid = record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), cached)
        result = run_plan(self.store, plan, collector=lambda *a, **k: self.fail("Recent refusal cache"), progress=lambda _: None)
        child = result["children"][0]["batch_id"]
        observation = self.store.one("SELECT o.* FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (child,))
        value = json.loads(observation["page_json"])
        self.assertEqual(value["reused_observation_id"], oid)
        self.assertEqual(value["fetched_at"], cached["fetched_at"])
        self.assertEqual(value["sha256"], cached["sha256"])
        self.assertEqual(value["status"], 403)

    def test_report_and_cli_report_are_read_only_without_runner_or_collection(self):
        row = self.reference()
        plan = create_plan(self.store, [row["site_id"]])
        before = self.store.db.total_changes
        self.assertEqual(report(self.store, plan)["state"], "pending")
        self.assertEqual(self.store.db.total_changes, before)
        with patch("wp_public_triage.cli.runner_lock", side_effect=AssertionError("No lock for reports")), \
                patch("builtins.print"):
            self.assertEqual(main(["--db", str(self.path), "--resume", plan, "--report"]), 0)


if __name__ == "__main__":
    unittest.main()
