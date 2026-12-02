"""Synthetic stored HTTP observations: no network or real sites."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.availability import availability_catalog
from wp_public_triage.storage import Store, dumps


NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.network = patch("socket.create_connection", side_effect=AssertionError("Unexpected network"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def observation(self, site, status=200, *, path="/", hours=1, cms="WordPress",
                    cms_state="detected", public_state=None, analyzed=True, final=None, publication=None):
        url = site + path
        at = (NOW - timedelta(hours=hours)).isoformat()
        with self.store.transaction():
            sid = self.store.site(site)
            agency = self.store.agency(site, "Fixture")
            batch = self.store.create_batch({"city": "Fixture"}, source="path_check" if publication else "import")
            kind = "site_page" if publication else "client"
            task = self.store.enqueue(batch, agency, url, kind)
            oid = self.store.db.execute("""INSERT INTO observations
                (task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)""",
                (task, at, '{"text":"RAW_BODY_NOT_RETURNED"}', "{}", at)).lastrowid
            if analyzed:
                technical = {"source_url": final or url, "observed_at": at,
                             "public_state": {"state": public_state or ("http_error" if status >= 400 else "observable"),
                                              "status": status},
                             "cms": {"name": cms, "state": cms_state, "evidence": [{"value": "CMS_MARKER_NOT_RETURNED"}] if cms else []},
                             "technologies": [{"name": "SECRET_DIAGNOSTIC_NOT_RETURNED"}]}
                if publication:
                    self.store.db.execute("INSERT INTO path_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                          (oid, "paths-1", at, dumps({"technical": technical, "front": {"findings": [{"text": "TECHNICAL_FINDING_NOT_RETURNED"}]}})))
                else:
                    self.store.db.execute("INSERT INTO technical_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                                          (oid, "technology-3", at, dumps(technical)))
            if publication:
                source_id, source_url, source_at = publication
                evidence = {"kind": "published_internal_link", "site_id": sid, "source_observation_id": source_id,
                            "source_url": source_url, "source_observed_at": source_at, "url": url}
                parent = self.store.one("SELECT task_id FROM observations WHERE id=?", (source_id,))["task_id"]
                self.store.db.execute("INSERT INTO task_edges(task_id,parent_task_id,evidence_json,fingerprint) VALUES (?,?,?,?)",
                                      (task, parent, dumps(evidence), f"fixture-{oid}"))
        return sid, oid, url, at

    def catalog(self, **kwargs):
        with Store(self.store.path, readonly=True) as reader:
            with patch.object(reader, "rows", wraps=reader.rows) as reads:
                result = availability_catalog(reader, as_of=NOW, **kwargs)
                self.assertTrue(all("page_json" not in call.args[0] for call in reads.call_args_list))
                self.assertEqual(reader.db.total_changes, 0)
        return result

    def test_default_ignores_missing_only_and_separates_503(self):
        self.observation("https://outage.example", 500, hours=2)
        self.observation("https://temporary.example", 503)
        self.observation("https://missing.example", 404)
        self.observation("https://normal.example")
        data = self.catalog()
        self.assertEqual(data["counts"], {"server":1, "temporary":1, "missing":1})
        self.assertEqual(data["total"], 2)
        self.assertEqual({row["category"] for row in data["sites"]}, {"server", "temporary"})
        self.assertEqual(self.catalog(category="all")["total"], 3)
        self.assertEqual(self.catalog(category="missing")["total"], 1)
        self.assertEqual(self.catalog(search="OUTAGE")["total"], 1)
        encoded = json.dumps(data)
        self.assertNotIn("NOT_RETURNED", encoded)
        self.assertEqual(set(data["sites"][0]), {"site","category","observed_at","freshness","wordpress_observed_at"})

    def test_older_observations_are_separate_and_later_result_wins(self):
        self.observation("https://old.example", 502, hours=55)
        self.observation("https://new.example", 500)
        for host, status, options in (
            ("fixed", 200, {}),
            ("blocked", 403, {"public_state":"blocked"}),
            ("unanalysed", 200, {"analyzed":False}),
            ("changed", 500, {"cms":"Other"}),
            ("redirect", 500, {"public_state":"redirected", "final":"https://elsewhere.example/"}),
        ):
            site = f"https://{host}.example"
            self.observation(site, 500, hours=60)
            self.observation(site, status, **options)
        self.observation("https://probable.example", 500, cms_state="probable")
        self.observation("https://future.example", 500, hours=-1)
        self.assertEqual(self.catalog()["total"], 2)
        self.assertEqual(self.catalog(period="recent")["sites"][0]["freshness"], "recent")
        self.assertEqual(self.catalog(period="historical")["sites"][0]["freshness"], "historical")
        self.assertEqual(self.catalog(period="historical")["total"], 1)

    def test_published_paths_only_and_mixed_site_deduplicated(self):
        site = "https://site.example"
        _, oid, url, at = self.observation(site, hours=4)
        proof = oid, url, at
        self.observation(site, 404, path="/missing", hours=3, publication=proof)
        self.observation(site, 502, path="/service", hours=2, publication=proof)
        # An exact URL from an unverified old reference must not supply a case.
        self.observation("https://unproved.example", path="/", hours=5)
        self.observation("https://unproved.example", status=500, path="/not-published", hours=3)
        result = self.catalog(category="all")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["sites"][0]["category"], "server")
        self.assertNotIn("/service", json.dumps(result))
        self.assertNotIn("/missing", json.dumps(result))
        # A later publisher observation invalidates the old link receipt.
        self.observation(site, hours=1)
        self.assertEqual(self.catalog(category="all")["total"], 0)

    def test_old_missing_subpage_never_becomes_a_current_case(self):
        site = "https://older.example"
        _, oid, url, at = self.observation(site, hours=72)
        self.observation(site, 404, path="/old", hours=70, publication=(oid,url,at))
        self.assertEqual(self.catalog(category="all")["total"], 0)

    def test_alias_and_exclusion(self):
        first, observation, _, _ = self.observation("http://alias.example", 500, hours=3)
        second, _, _, _ = self.observation("https://www.alias.example", 500, hours=2)
        with self.store.transaction():
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,301)",
                                  (first, observation, "http://alias.example/", "https://www.alias.example/"))
        self.assertEqual(self.catalog()["total"], 1)
        self.observation("https://www.alias.example", 200, hours=1)
        self.assertEqual(self.catalog()["total"], 0)
        self.observation("https://www.alias.example", 500, hours=.5)
        with self.store.transaction():
            agency = self.store.agency("https://agency.example", "Agence")
            rel = self.store.db.execute("INSERT INTO relations(agency_id,site_id,identity_key) VALUES (?,?,?)",
                                        (agency, second, "fixture")).lastrowid
            self.store.review(rel, "rejected", "Fixture")
        self.assertEqual(self.catalog()["total"], 0)

    def test_pagination_validated_and_read_only(self):
        for n in range(3):
            self.observation(f"https://fixture-{n}.example", 500)
        page = self.catalog(limit=2)
        self.assertEqual(page["next_offset"], 2)
        other = self.catalog(limit=2, offset=2)
        self.assertEqual(other["total"], 3)
        self.assertIsNone(other["next_offset"])
        self.assertNotIn(other["sites"][0], page["sites"])
        for options in ({"category":"exposed"}, {"period":"invalid"}, {"limit":101}, {"limit":0},
                        {"offset":-1}, {"search":"a"*121}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.catalog(**options)
