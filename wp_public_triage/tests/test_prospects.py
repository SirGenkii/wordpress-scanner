"""Read-only commercial provenance; no technical selection or sensitive fields."""
import json
import unittest

from wp_public_triage.business_identity import IDENTITY_VERSION
from wp_public_triage.business_review import review_business
from wp_public_triage.prospects import prospect_catalog
from wp_public_triage.storage import Store, dumps
from wp_public_triage.tests import test_corpus as fixture
from wp_public_triage.tests import test_public_business_links as link_fixture


class ProspectCatalogTests(unittest.TestCase):
    setUp = fixture.CorpusTests.setUp
    tearDown = fixture.CorpusTests.tearDown
    batch = fixture.CorpusTests.batch
    agency = fixture.CorpusTests.agency
    observation = fixture.CorpusTests.observation
    reference = fixture.CorpusTests.reference
    business = fixture.CorpusTests.business

    def claim(self, batch, agency, url, *, name=None, date=fixture.EARLY, **changes):
        self._claim_seq = getattr(self, "_claim_seq", 0) + 1
        source = f"https://agency-{agency}.example/portfolio/{self._claim_seq}/"
        observation = self.observation(batch, agency, source, "project", observed_at=date)
        with self.store.transaction():
            return self.store.claim(agency, observation, {
                "url": url, "state": "candidate", "source_url": source, "client_name": name,
                "context": "RAW_CONTEXT_NOT_A_FIELD", **changes,
            })

    def catalog(self, **kwargs):
        with Store(self.store.path, readonly=True) as reader:
            return prospect_catalog(reader, **kwargs)

    def test_same_identity_business_and_agency_sources_keep_independent_proof_and_reviews(self):
        agency_batch = self.batch()
        business_batch, same_context = self.batch("business"), self.batch("business")
        agency = self.agency()
        url = fixture.CLIENT
        relation = self.claim(agency_batch, agency, url, name="Nom revendiqué", date=fixture.LATE)
        old_target = self.business(business_batch)
        target = self.business(same_context)
        self.store.review(relation, "accepted", "REVIEW_REASON_NOT_A_FIELD")
        review_business(self.store, old_target, "rejected", "BUSINESS_REASON_NOT_A_FIELD")
        org = self.store.one("SELECT organization_id FROM business_targets WHERE id=?", (target,))["organization_id"]
        observation = self.observation(same_context, org, url)
        with self.store.transaction():
            self.store.db.execute("""INSERT INTO business_assessments(target_id,observation_id,analyzer_version,analyzed_at,result_json)
                                     VALUES (?,?,?,?,?)""",
                                  (target, observation, IDENTITY_VERSION, fixture.EARLY,
                                   dumps({"name": "École Exemple", "identity_state": "observed",
                                          "identity_evidence": [{"snippet": "EVIDENCE_TEXT_NOT_A_FIELD"}]})))
        result = self.catalog(search="eCOle")
        self.assertEqual(result["total"], 1)
        row = result["prospects"][0]
        self.assertEqual(row["name"], "École Exemple")
        self.assertEqual(row["qualification"], "identity_observed")
        self.assertEqual(row["name_kind"], "observed")
        self.assertEqual(row["channel"], "mixed")
        self.assertEqual(row["decision"], "mixed")
        self.assertEqual(row["provenance_count"], 3)
        self.assertEqual({p["channel"] for p in row["provenance"]}, {"business", "agency_references"})
        proof = next(p for p in row["provenance"] if p["channel"] == "agency_references")
        self.assertIn("non confirmée", proof["context"])
        self.assertEqual(self.catalog(channel="business", decision="mixed")["total"], 1)
        self.assertEqual(self.catalog(channel="agency_references")["total"], 1)
        self.assertEqual(self.catalog(decision="accepted")["total"], 0)
        output = json.dumps(result)
        for sentinel in ("RAW_CONTEXT_NOT_A_FIELD", "REVIEW_REASON_NOT_A_FIELD",
                         "BUSINESS_REASON_NOT_A_FIELD", "EVIDENCE_TEXT_NOT_A_FIELD"):
            self.assertNotIn(sentinel, output)

    def test_only_active_dated_commercial_proofs_from_allowed_sources(self):
        agency = self.agency()
        ordinary = self.batch()
        self.claim(ordinary, agency, "https://yes.example/", name="Yes")
        self.claim(ordinary, agency, "https://ambiguous.example/", state="ambiguous")
        self.claim(ordinary, agency, "https://partial.example/", partial_source=True)
        self.claim(ordinary, agency, "https://notproved.example/", source_url=None)
        self.claim(ordinary, agency, "https://private-proof.example/", source_url="http://localhost/")
        self.claim(ordinary, agency, "https://action-proof.example/", source_url="https://agency.example/?action=fixture")
        self.claim(ordinary, agency, "https://credential-proof.example/", source_url="https://fixture:fixture@agency.example/")
        excluded = self.claim(ordinary, agency, "https://reclassified.example/")
        c = self.store.one("SELECT id,observation_id FROM claims WHERE relation_id=?", (excluded,))
        with self.store.transaction():
            analysis_id = self.store.db.execute("""INSERT INTO extraction_history(observation_id,extractor_version,analyzed_at,extraction_json)
                                 VALUES (?,?,?,?)""", (c["observation_id"], "fixture", fixture.EARLY, "{}")).lastrowid
            self.store.db.execute("""INSERT INTO claim_assessments(claim_id,analysis_id,state,reason,assessed_at)
                                     VALUES (?,?,?,?,?)""", (c["id"], analysis_id, "excluded", "fixture", fixture.EARLY))
        disallowed = self.batch("dataforseo", search_preset="fixture", prepared_for_hunt="fixture")
        self.claim(disallowed, agency, "https://excluded-campaign.example/")
        self.claim(self.batch("extension", parent_batch_id=disallowed), agency, "https://excluded-child.example/")
        self.claim(self.batch("extension", parent_batch_id=ordinary), agency, "https://regular-child.example/")
        self.business(self.batch("business"), "https://direct.example/")
        self.business(self.batch("business"), "https://www.pagesjaunes.fr/pros/123")
        self.business(self.batch("business", direct_discovery_kind="public-error-search-1"), "https://error-scope.example/")
        self.business(self.batch("business", database_source="technology"), "https://technology-scope.example/")
        self.business(self.batch("business", search_profile="ecommerce"), "https://technology-profile.example/")
        result = self.catalog()
        self.assertEqual({r["site"] for r in result["prospects"]},
                         {"https://yes.example", "https://regular-child.example", "https://direct.example"})

    def test_conflicting_claims_stay_unknown_and_provenance_is_bounded(self):
        batch = self.batch()
        url = fixture.CLIENT
        for i in range(5):
            self.claim(batch, self.agency(str(i)), url, name="Marque A" if i % 2 else "Marque B")
        row = self.catalog()["prospects"][0]
        self.assertIsNone(row["name"])
        self.assertEqual(row["qualification"], "unknown")
        self.assertEqual(row["name_kind"], "unknown")
        self.assertEqual(row["provenance_count"], 5)
        self.assertEqual(len(row["provenance"]), 3)

    def test_pagination_and_literal_search_do_not_crop_whole_corpus_filters(self):
        batch = self.batch()
        agency = self.agency()
        source = "https://agency.example/portfolio/"
        observation = self.observation(batch, agency, source, "project")
        with self.store.transaction():
            for i in range(61):
                self.store.claim(agency, observation, {"url": f"https://fixture-{i:03}.example/",
                    "state": "candidate", "source_url": source})
        a = self.catalog(order="alphabetical", limit=25)
        b = self.catalog(order="alphabetical", limit=25, offset=25)
        d = self.catalog(order="alphabetical", limit=25, offset=50)
        self.assertEqual([len(x["prospects"]) for x in (a,b,d)], [25,25,11])
        self.assertEqual([x["total"] for x in (a,b,d)], [61,61,61])
        self.assertEqual([x["next_offset"] for x in (a,b,d)], [25,50,None])
        sites = [r["site"] for p in (a,b,d) for r in p["prospects"]]
        self.assertEqual(sites, sorted(sites))
        self.assertEqual(len(set(sites)), 61)
        self.assertEqual(self.catalog(search="fixture-060.example")["total"], 1)
        self.assertEqual(self.catalog(search="%")["total"], 0)
        self.assertEqual(self.catalog(search="' OR 1=1 --")["total"], 0)
        beyond = self.catalog(offset=1000, limit=25)
        self.assertEqual(beyond["total"], 61)
        self.assertEqual(beyond["prospects"], [])

    def test_read_only_and_strict_list_contract(self):
        self.reference(self.batch(), self.agency())
        with Store(self.store.path, readonly=True) as reader:
            trace = []
            reader.db.set_trace_callback(trace.append)
            result = prospect_catalog(reader)
            self.assertEqual(reader.db.total_changes, 0)
            self.assertEqual(result["total"], 1)
            self.assertEqual(set(result["prospects"][0]), {"site_id","site","name","name_kind","qualification",
                "decision","observed_at","provenance_count","channel","channels","provenance"})
            forbidden = ("page_json", "technical_analyses", "front_analyses", "path_analyses", "site_notes",
                         "browser_observations", "api_calls")
            self.assertFalse(any(token in sql.lower() for sql in trace for token in forbidden))
        for kwargs in ({"limit": 24}, {"limit": 101}, {"limit": True}, {"offset": -1},
                       {"offset": 1_000_001}, {"channel": "unknown"}, {"decision": "other"},
                       {"order": "score"}, {"search": "x"*121}, {"search": "x\n"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.catalog(**kwargs)


class ProspectPublishedLinkTests(unittest.TestCase):
    setUp = link_fixture.PublicBusinessLinksTests.setUp
    tearDown = link_fixture.PublicBusinessLinksTests.tearDown
    organization = link_fixture.PublicBusinessLinksTests.organization
    source = link_fixture.PublicBusinessLinksTests.source

    def test_frozen_ordinary_published_link_remains_commercial_without_reopening_body(self):
        from wp_public_triage.business import _seed_businesses
        from wp_public_triage.public_business_links import create_public_business_links
        source_id = self.source()
        manifest = create_public_business_links(self.store, [source_id])
        child = manifest["children"][0]["batch_id"]
        _seed_businesses(self.store, child)
        with Store(self.store.path, readonly=True) as reader:
            traces = []
            reader.db.set_trace_callback(traces.append)
            result = prospect_catalog(reader)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["prospects"][0]["provenance"][0]["context"].split(" · ")[0],
                             "Site désigné dans une fiche publique")
            self.assertFalse(any("page_json" in query for query in traces))
        source_batch = manifest["links"][0]["source_batch_id"]
        # A child may not launder a subsequently excluded technical-origin
        # scope merely because its own discovery source looks commercial.
        cfg = self.store.batch(source_batch)["config"]
        cfg["prepared_for_hunt"] = "fixture"
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(cfg), source_batch))
        with Store(self.store.path, readonly=True) as reader:
            self.assertEqual(prospect_catalog(reader)["total"], 0)


if __name__ == "__main__":
    unittest.main()
