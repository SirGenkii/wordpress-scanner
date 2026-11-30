"""Global identities, cross-batch evidence and independent human decisions."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import business_configuration
from wp_public_triage.business_review import review_business
from wp_public_triage.corpus import _summary_observations, corpus_site_detail, corpus_snapshot
from wp_public_triage.pipeline import configuration
from wp_public_triage.review import add_note, add_to_list, create_list
from wp_public_triage.storage import Store, dumps
from wp_public_triage.technology import ANALYZER_VERSION


CLIENT = "https://client.example/"
EARLY = "2026-11-20T00:00:00+00:00"
LATE = "2026-11-22T00:00:00+00:00"


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / "corpus.sqlite3")
        self.network = patch("socket.create_connection", side_effect=AssertionError("Corpus reads must not use the network"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.directory.cleanup()

    def batch(self, source="import", **overrides):
        config = business_configuration() if source == "business" else configuration()
        return self.store.create_batch({**config, **overrides}, source=source)

    def agency(self, suffix="a"):
        with self.store.transaction():
            return self.store.agency(f"https://agency-{suffix}.example/", "Agence " + suffix)

    def observation(self, batch, agency, url, kind="client", observed_at=EARLY):
        with self.store.transaction():
            task = self.store.enqueue(batch, agency, url, kind)
            page = {"requested_url": url, "final_url": url, "fetched_at": observed_at,
                    "status": 200, "content_type": "text/html", "sha256": "synthetic"}
            cursor = self.store.db.execute("""INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at)
                                              VALUES (?,?,?,?,?)""",
                                           (task, observed_at, dumps(page), "{}", "2100-01-01T00:00:00+00:00"))
            self.store.db.execute("UPDATE tasks SET state='done' WHERE id=?", (task,))
            return cursor.lastrowid

    def reference(self, batch, agency, url=CLIENT, state="candidate"):
        source = f"https://agency-{agency}.example/realisations/client/"
        observation = self.observation(batch, agency, source, kind="project")
        with self.store.transaction():
            relation = self.store.claim(agency, observation, {"url": url, "state": state,
                                                             "source_url": source, "anchor": "Visiter le site",
                                                             "context": "Une référence revendiquée"})
        return relation

    def analysis(self, observation, cms="WordPress", public="observable", analyzed_at=EARLY):
        result = {"analyzer_version": ANALYZER_VERSION, "title": "Exemple",
                  "cms": {"state": "detected" if cms else "unknown", "name": cms, "evidence": [], "candidates": []},
                  "public_state": {"state": public, "status": 200 if public == "observable" else 500 if public == "http_error" else 403,
                                   "coverage": "html" if public == "observable" else "none"},
                  "technologies": []}
        with self.store.transaction():
            self.store.db.execute("""INSERT INTO technical_analyses(observation_id,analyzer_version,analyzed_at,result_json)
                                     VALUES (?,?,?,?)""", (observation, ANALYZER_VERSION, analyzed_at, dumps(result)))

    def business(self, batch, url=CLIENT):
        with self.store.transaction():
            site = self.store.site(url)
            organization = self.store.one("SELECT id FROM organizations WHERE site_id=?", (site,))
            if organization is None:
                organization = {"id": self.store.db.execute("INSERT INTO organizations(site_id,name,role) VALUES (?,?,?)",
                                                            (site, "Entreprise candidate", "business")).lastrowid}
            cursor = self.store.db.execute("INSERT INTO business_targets(batch_id,site_id,organization_id) VALUES (?,?,?)",
                                            (batch, site, organization["id"]))
            target = cursor.lastrowid
            discovery = self.store.add_discovery(batch, "import", "plombier " + self.store.batch(batch)["city"],
                                                {"url": url, "title": "Entreprise candidate"}, observed_at=EARLY)
            self.store.enqueue(batch, organization["id"], url, "client", discovery_id=discovery)
        return target

    def readonly(self):
        self.store.db.execute("PRAGMA query_only=ON")
        return self.store.db.total_changes

    def test_two_agencies_and_two_batches_share_one_identity_and_keep_claims(self):
        first, second = self.batch(), self.batch()
        agency_a, agency_b = self.agency("a"), self.agency("b")
        relation_a = self.reference(first, agency_a)
        self.reference(second, agency_a)
        relation_b = self.reference(second, agency_b)
        old = self.observation(first, agency_a, CLIENT)
        self.analysis(old)
        current = self.observation(second, agency_b, CLIENT, observed_at=LATE)
        self.analysis(current)
        site_id = self.store.one("SELECT site_id FROM relations WHERE id=?", (relation_a,))["site_id"]
        self.store.review(relation_a, "accepted", "Relation relue")
        self.store.review(relation_b, "rejected", "Attribution incorrecte")
        add_note(self.store, site_id, "Conserver la revue et toutes les sources")
        selected = create_list(self.store, "À vérifier")
        add_to_list(self.store, selected["id"], site_id)
        before = self.readonly()
        state = corpus_snapshot(self.store)
        self.assertEqual(len(state["sites"]), 1)
        site = state["sites"][0]
        self.assertEqual(site["agency_ids"], [agency_a, agency_b])
        self.assertEqual(set(site["relation_ids"]), {relation_a, relation_b})
        self.assertEqual(len(site["claim_ids"]), 3)
        self.assertEqual(len(site["provenances"]), 3)
        self.assertEqual(set(site["provenance_batch_ids"]), {first, second})
        self.assertEqual(site["observed_at"], LATE)
        self.assertEqual(site["human_decision"], "mixed")
        self.assertEqual(site["notes_count"], 1)
        detail = corpus_site_detail(self.store, site_id)
        self.assertEqual(len(detail["technical_observations"]), 2)
        self.assertEqual(len(detail["relations"]), 2)
        self.assertEqual(detail["notes"][0]["body"], "Conserver la revue et toutes les sources")
        self.assertEqual(detail["lists"][0]["id"], selected["id"])
        self.assertEqual({row["review"]["decision"] for row in detail["relations"]}, {"accepted", "rejected"})
        self.assertEqual(corpus_snapshot(self.store), state)
        self.assertEqual(self.store.db.total_changes, before)

    def test_business_and_agency_evidence_keep_every_business_context_and_decision(self):
        agency_batch, lyon, grenoble, lyon_again = self.batch(), self.batch("business"), self.batch("business", city="Grenoble"), self.batch("business")
        agency = self.agency()
        relation = self.reference(agency_batch, agency)
        first = self.business(lyon)
        second = self.business(grenoble)
        third = self.business(lyon_again)
        self.store.review(relation, "rejected", "Pas de réalisation prouvée")
        review_business(self.store, first, "rejected", "Mauvaise identité dans ce contexte")
        review_business(self.store, second, "accepted", "Contexte Grenoble confirmé")
        self.readonly()
        state = corpus_snapshot(self.store)
        self.assertEqual(len(state["sites"]), 1)
        site = state["sites"][0]
        self.assertEqual(site["discovery_channels"], ["agency_references", "business"])
        self.assertEqual(site["discovery_channel"], "mixed")
        self.assertEqual(len(site["business_contexts"]), 3)
        contexts = {row["target_id"]: row for row in site["business_contexts"]}
        self.assertEqual(contexts[first]["review"]["decision"], "rejected")
        self.assertEqual(contexts[third]["review"]["decision"], "rejected")
        self.assertEqual(contexts[second]["review"]["decision"], "accepted")
        self.assertEqual(contexts[second]["city"], "Grenoble")
        self.assertEqual(contexts[third]["city"], "Lyon")
        self.assertEqual(len(site["provenance_batch_ids"]), 4)
        detail = corpus_site_detail(self.store, site["site_id"])
        self.assertEqual(len(detail["relations"]), 1)
        self.assertEqual(detail["relations"][0]["id"], relation)

    def test_latest_observation_wins_over_later_analysis_of_an_old_wordpress_page(self):
        old_batch, new_batch = self.batch(), self.batch(source="front_check")
        agency = self.agency()
        self.reference(old_batch, agency)
        old = self.observation(old_batch, agency, CLIENT)
        recent = self.observation(new_batch, agency, CLIENT, observed_at=LATE)
        self.analysis(recent, cms=None, public="blocked", analyzed_at=LATE)
        self.analysis(old, analyzed_at="2026-11-23T12:00:00+00:00")
        self.readonly()
        state = corpus_snapshot(self.store)
        self.assertNotIn(new_batch, {row["id"] for row in state["batches"]})
        site = state["sites"][0]
        self.assertEqual(site["observation_id"], recent)
        self.assertEqual(site["observation_source_batch_id"], new_batch)
        self.assertEqual(site["public_state"]["state"], "blocked")
        self.assertEqual(site["cms"]["state"], "unknown")
        self.assertEqual(site["provenance_batch_ids"], [old_batch])

    def test_directory_and_agency_only_are_not_prospects_and_showcase_is_separate(self):
        business_batch, agency_batch = self.batch("business"), self.batch()
        self.business(business_batch, "https://www.pagesjaunes.fr/pros/123")
        agency = self.agency()
        self.reference(agency_batch, agency, "https://showcase.example/", state="ambiguous")
        direct_batch = self.batch("business")
        self.business(direct_batch, "https://direct.example/")
        self.readonly()
        state = corpus_snapshot(self.store)
        self.assertEqual({site["site"] for site in state["sites"]}, {"https://showcase.example", "https://direct.example"})
        showcase = next(site for site in state["sites"] if site["ambiguous_showcase"])
        self.assertEqual(showcase["reference_state"], "ambiguous")
        direct = next(site for site in state["sites"] if not site["ambiguous_showcase"])
        self.assertEqual(corpus_site_detail(self.store, direct["site_id"])["relations"], [])

    def test_proven_cached_copy_keeps_source_analysis_without_inventing_an_analysis(self):
        first, second = self.batch(), self.batch()
        agency = self.agency()
        self.reference(first, agency)
        origin = self.observation(first, agency, CLIENT)
        self.analysis(origin)
        copy = self.observation(second, agency, CLIENT)
        with self.store.transaction():
            page = json.loads(self.store.one("SELECT page_json FROM observations WHERE id=?", (copy,))["page_json"])
            page["reused_observation_id"] = origin
            self.store.db.execute("UPDATE observations SET page_json=? WHERE id=?", (dumps(page), copy))
        self.readonly()
        site = corpus_snapshot(self.store)["sites"][0]
        self.assertEqual(site["cms"]["name"], "WordPress")
        self.assertEqual(site["observation_id"], origin)
        self.assertEqual(len(site["technical_observations"]), 2)
        copied_row = next(row for row in site["technical_observations"] if row["observation_id"] == copy)
        self.assertEqual(copied_row["duplicate_cached_observation_of"], origin)
        self.assertIsNone(copied_row["result"])
        self.assertIsNone(copied_row["analysis_id"])

    def test_identical_hash_does_not_prove_cache_reuse_or_mask_unanalyzed_collection(self):
        first, second = self.batch(), self.batch()
        agency = self.agency()
        self.reference(first, agency)
        origin = self.observation(first, agency, CLIENT)
        self.analysis(origin)
        independent = self.observation(second, agency, CLIENT)
        self.readonly()
        site = corpus_snapshot(self.store)["sites"][0]
        self.assertEqual(site["observation_id"], independent)
        self.assertEqual(site["cms"]["state"], "unknown")
        self.assertEqual(site["public_state"]["state"], "not_analyzed")

    def test_summary_skips_origin_reads_for_analyzed_unobserved_and_unprovable_rows(self):
        rows = [
            {"observation_id": 1, "url": CLIENT, "observed_at": EARLY,
             "observation_sha256": "same", "result": {"analysis": "origin"}},
            {"observation_id": 2, "url": CLIENT, "observed_at": EARLY,
             "observation_sha256": "same", "result": {"analysis": "copy"}},
            {"observation_id": None, "result": None, "observation_sha256": None},
            {"observation_id": 3, "result": None, "observation_sha256": ""},
        ]
        with patch.object(self.store, "rows", side_effect=AssertionError("No global observation scan")), \
             patch.object(self.store, "one", side_effect=AssertionError("No raw lookup needed")):
            summary = _summary_observations(self.store, rows)
        self.assertEqual(summary, rows)
        self.assertTrue(all(left is right for left, right in zip(summary, rows)))
        self.assertTrue(all("duplicate_cached_observation_of" not in row for row in rows))

    def test_summary_resolves_proven_cache_chain_with_primary_key_lookups_only(self):
        agency = self.agency()
        ids = [self.observation(self.batch(), agency, CLIENT) for _ in range(3)]
        for copy, origin in zip(ids[1:], ids):
            with self.store.transaction():
                self.store.db.execute("UPDATE observations SET page_json=json_set(page_json,'$.reused_observation_id',?) WHERE id=?",
                                      (origin, copy))
        rows = [{"observation_id": observation, "url": CLIENT, "observed_at": EARLY,
                 "observation_sha256": "synthetic", "result": {"analysis": "original"} if index == 0 else None}
                for index, observation in enumerate(ids)]
        with patch.object(self.store, "rows", side_effect=AssertionError("No global observation scan")), \
             patch.object(self.store, "one", wraps=self.store.one) as lookup:
            summary = _summary_observations(self.store, rows)
        self.assertEqual(summary, [rows[0]])
        self.assertEqual([row["duplicate_cached_observation_of"] for row in rows[1:]], [ids[0], ids[0]])
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual({call.args[1] for call in lookup.call_args_list}, {(ids[1],), (ids[2],)})
        self.assertTrue(all("WHERE id=?" in call.args[0] for call in lookup.call_args_list))
        self.assertTrue(all(row["result"] is None for row in rows[1:]))

    def test_summary_preserves_unanalyzed_cycles_and_missing_origins(self):
        agency = self.agency()
        ids = [self.observation(self.batch(), agency, CLIENT) for _ in range(3)]
        for copy, origin in [(ids[0], ids[1]), (ids[1], ids[0]), (ids[2], 999999)]:
            with self.store.transaction():
                self.store.db.execute("UPDATE observations SET page_json=json_set(page_json,'$.reused_observation_id',?) WHERE id=?",
                                      (origin, copy))
        rows = [{"observation_id": observation, "url": CLIENT, "observed_at": EARLY,
                 "observation_sha256": "synthetic", "result": None} for observation in ids]
        with patch.object(self.store, "rows", side_effect=AssertionError("No global observation scan")), \
             patch.object(self.store, "one", wraps=self.store.one) as lookup:
            summary = _summary_observations(self.store, rows)
        self.assertEqual(summary, rows)
        self.assertEqual(lookup.call_count, 3)
        self.assertTrue(all("duplicate_cached_observation_of" not in row for row in rows))

    def test_summary_never_borrows_across_url_date_or_hash_mismatch(self):
        agency = self.agency()
        origin = self.observation(self.batch(), agency, CLIENT)
        copy = self.observation(self.batch(), agency, CLIENT)
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET page_json=json_set(page_json,'$.reused_observation_id',?) WHERE id=?",
                                  (origin, copy))
        original = {"observation_id": origin, "url": CLIENT, "observed_at": EARLY,
                    "observation_sha256": "synthetic", "result": {"analysis": "original"}}
        for mismatch in [{"url": "https://other.example/"}, {"observed_at": LATE},
                         {"observation_sha256": "different"}, {"observation_sha256": None}]:
            with self.subTest(mismatch=mismatch):
                unproven = {**original, "observation_id": copy, "result": None, **mismatch}
                summary = _summary_observations(self.store, [original, unproven])
                self.assertEqual(summary, [original, unproven])
                self.assertNotIn("duplicate_cached_observation_of", unproven)

    def test_new_http_failure_preserves_dated_wordpress_history_without_current_detection(self):
        first, second = self.batch(), self.batch(source="front_check")
        agency = self.agency()
        self.reference(first, agency)
        original = self.observation(first, agency, CLIENT)
        self.analysis(original)
        recent = self.observation(second, agency, CLIENT, observed_at=LATE)
        self.analysis(recent, cms=None, public="http_error", analyzed_at=LATE)
        self.readonly()
        site = corpus_snapshot(self.store)["sites"][0]
        self.assertEqual(site["cms"]["state"], "unknown")
        self.assertEqual(site["public_state"]["status"], 500)
        self.assertEqual(site["observed_at"], LATE)
        history = site["wordpress_history"]
        self.assertEqual(history["state"], "detected")
        self.assertEqual(history["observed_at"], EARLY)
        self.assertFalse(history["current"])
        self.assertEqual([row["observation_id"] for row in history["observations"]], [original])

    def test_new_shopify_detection_keeps_wordpress_history_as_noncurrent(self):
        first, second = self.batch(), self.batch()
        agency = self.agency()
        self.reference(first, agency)
        original = self.observation(first, agency, CLIENT)
        self.analysis(original)
        recent = self.observation(second, agency, CLIENT, observed_at=LATE)
        self.analysis(recent, cms="Shopify", analyzed_at=LATE)
        self.readonly()
        site = corpus_snapshot(self.store)["sites"][0]
        self.assertEqual(site["cms"]["name"], "Shopify")
        self.assertEqual(site["wordpress_history"]["state"], "detected")
        self.assertEqual(site["wordpress_history"]["observed_at"], EARLY)
        self.assertFalse(site["wordpress_history"]["current"])

    def test_www_alias_evidence_does_not_merge_distinct_site_ids(self):
        batch = self.batch()
        agency = self.agency()
        self.reference(batch, agency)
        # Deux tâches sources permettent deux claims distinctes dans le même lot.
        source = self.observation(batch, agency, "https://agency.example/realisations/second/", kind="project")
        with self.store.transaction():
            self.store.claim(agency, source, {"url": "https://www.client.example/", "state": "candidate", "source_url": "https://agency.example/realisations/second/"})
            site_id = self.store.site(CLIENT)
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)",
                                  (site_id, source, CLIENT, "https://www.client.example/", 301))
        self.readonly()
        sites = corpus_snapshot(self.store)["sites"]
        self.assertEqual(len(sites), 2)
        self.assertNotEqual(sites[0]["site_id"], sites[1]["site_id"])

    def test_empty_corpus_and_unknown_detail_remain_read_only(self):
        before = self.readonly()
        state = corpus_snapshot(self.store)
        self.assertEqual(state["batch"]["id"], "all")
        self.assertEqual(state["sites"], [])
        self.assertEqual(state["api_global"]["committed_usd"], "0")
        with self.assertRaises(ValueError):
            corpus_site_detail(self.store, 999)
        with self.assertRaises(ValueError):
            corpus_site_detail(self.store, True)
        self.assertEqual(self.store.db.total_changes, before)


if __name__ == "__main__":
    unittest.main()
