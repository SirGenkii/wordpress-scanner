"""Portable snapshots carry evidence and reviews, never provider secrets."""
import csv
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zipfile

from wp_public_triage.analysis_export import build_analysis_archive, open_download
from wp_public_triage.management import _save, create_export, get_job
from wp_public_triage.pipeline import record_page
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import html_page
from wp_public_triage.tests.test_refresh import additional_parent


class AnalysisExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        network.start()
        self.addCleanup(network.stop)
        self.batch, self.site = additional_parent(self.store, "https://client.example/")
        relation = self.store.one("SELECT id FROM relations WHERE site_id=?", (self.site,))
        self.store.review(relation["id"], "ambiguous", "Qualification humaine conservée", actor="owner")
        with self.store.transaction():
            self.store.db.execute("INSERT INTO site_notes(site_id,body,actor,created_at) VALUES (?,?,?,?)",
                                  (self.site, "Note humaine datée", "owner", now()))
            self.store.db.execute("INSERT INTO metadata VALUES ('private_provider',?)", (dumps({"password": "PRIVATE_API_SECRET"}),))
        call, _ = self.store.reserve_api(self.batch, "account", "account", "0")
        self.store.finish_api(call["id"], result={"cost_usd": "0", "password": "PRIVATE_API_SECRET", "login": "PRIVATE_LOGIN"})
        config = self.store.batch(self.batch)["config"]
        config["api_key"] = "PRIVATE_CONFIG_KEY"
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config), self.batch))
        (self.path.parent / ".env.local").write_text("DATAFORSEO_PASSWORD=PRIVATE_FILE_SECRET\n")

    def build(self, payload=None, **options):
        export_id = uuid.uuid4().hex
        with Store(self.path, readonly=True) as read:
            result = build_analysis_archive(read, export_id, payload or {"scope": "all", "include_html": False}, **options)
        path = self.path.parent / "exports" / "agent-bundles" / result["filename"]
        return result, path

    def jsonl(self, zipped, table):
        return [json.loads(line) for line in zipped.read("tables/" + table + ".jsonl").splitlines()]

    def browser_capture(self, url="https://client.example/", *, expired=False, outside=False, dom_text="Page publique"):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        directory = self.path.parent / ("outside-browser" if outside else "browser")
        directory.mkdir(exist_ok=True)
        path = directory / (uuid.uuid4().hex + ".png")
        path.write_bytes(png)
        agency = self.store.one("SELECT id FROM organizations LIMIT 1")["id"]
        with self.store.transaction():
            task = self.store.enqueue(self.batch, agency, url, "browser")
            capture = {"state": "observed", "requested_url": url, "final_url": url, "dom": {"visible_text": dom_text},
                       "screenshot": {"path": str(path), "sha256": hashlib.sha256(png).hexdigest(),
                                      "size_bytes": len(png), "width": 1, "height": 1}}
            expiry = datetime.now(timezone.utc) + timedelta(days=-1 if expired else 1)
            cursor = self.store.db.execute("INSERT INTO browser_observations(task_id,observed_at,recorded_at,renderer_version,capture_json,artifacts_expires_at) VALUES (?,?,?,?,?,?)",
                (task, now(), now(), "synthetic", dumps(capture), expiry.isoformat()))
        return cursor.lastrowid, path, png

    def test_browser_pixels_are_optional_scoped_and_hashed_without_local_paths(self):
        ident, local_path, png = self.browser_capture()
        _, default = self.build()
        with zipfile.ZipFile(default) as zipped:
            self.assertFalse(any(name.startswith("evidence/browser/") for name in zipped.namelist()))
            facts = self.jsonl(zipped, "browser_observations")[0]["capture"]["screenshot"]
            self.assertEqual(facts["sha256"], hashlib.sha256(png).hexdigest())
            self.assertNotIn("path", facts)
            self.assertNotIn(str(local_path).encode(), b"\n".join(zipped.read(name) for name in zipped.namelist()))
        additional_parent(self.store, "https://unrelated.example/")
        other, _, _ = self.browser_capture("https://unrelated.example/")
        result, archive = self.build({"scope": "site", "site_id": self.site, "include_html": True})
        with zipfile.ZipFile(archive) as zipped:
            filename = f"evidence/browser/{ident}.png"
            self.assertEqual(zipped.read(filename), png)
            self.assertNotIn(f"evidence/browser/{other}.png", zipped.namelist())
            manifest = json.loads(zipped.read("manifest.json"))
            item = next(row for row in manifest["files"] if row["path"] == filename)
            self.assertEqual(item["browser_observation_id"], ident)
            self.assertEqual(item["sha256"], hashlib.sha256(png).hexdigest())
            self.assertEqual(manifest["screenshot_files"], 1)
            self.assertTrue(manifest["complete"])
        self.assertEqual(result["screenshot_files"], 1)

    def test_missing_expired_outside_and_linked_browser_pixels_are_explicit_omissions(self):
        for mode in ("expired", "missing", "outside", "symlink", "modified"):
            with self.subTest(mode=mode):
                ident, path, png = self.browser_capture("https://client.example/" + mode + "/", expired=mode == "expired", outside=mode == "outside")
                if mode == "missing":
                    path.unlink()
                elif mode == "symlink":
                    valid = path.with_name("target-" + path.name)
                    valid.write_bytes(png)
                    path.unlink()
                    path.symlink_to(valid)
                elif mode == "modified":
                    path.write_bytes(png + b"modified")
                result, archive = self.build({"scope": "all", "include_html": True})
                with zipfile.ZipFile(archive) as zipped:
                    self.assertNotIn(f"evidence/browser/{ident}.png", zipped.namelist())
                    manifest = json.loads(zipped.read("manifest.json"))
                    self.assertFalse(manifest["complete"])
                    self.assertTrue(any(row["browser_observation_id"] == ident for row in manifest["omissions"]))
                self.assertFalse(result["complete"])

    def test_possible_php_source_suppresses_screenshot_dom_and_rendered_text_evidence(self):
        url = "https://client.example/raw-source/"
        marker = "PRIVATE_PHP_VALUE_OMIT"
        agency = self.store.one("SELECT id FROM organizations LIMIT 1")["id"]
        with self.store.transaction():
            task = self.store.enqueue(self.batch, agency, url, "client")
        record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), html_page(
            url, '<?php $password="' + marker + '"; ?>', fetched_at=now(), content_type="text/plain"))
        ident, _, _ = self.browser_capture(url, dom_text='<?php $password="' + marker + '"; ?>')
        with self.store.transaction():
            self.store.db.execute("INSERT INTO browser_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                (ident, "synthetic", now(), dumps({"title": marker})))
        for include in (False, True):
            _, archive = self.build({"scope": "all", "include_html": include})
            with zipfile.ZipFile(archive) as zipped:
                self.assertNotIn(f"evidence/browser/{ident}.png", zipped.namelist())
                self.assertNotIn(marker.encode(), b"\n".join(zipped.read(name) for name in zipped.namelist()))
                if include:
                    manifest = json.loads(zipped.read("manifest.json"))
                    self.assertTrue(any(row["reason"] == "possible_php_source" for row in manifest["omissions"]))

    def test_default_bundle_is_consistent_inert_and_excludes_account_and_file_secrets(self):
        before = self.store.db.total_changes
        with patch.object(Store, "purge_raw", side_effect=AssertionError("Read snapshot")), \
                patch("wp_public_triage.cli.runner_lock", side_effect=AssertionError("No collector lock")):
            result, path = self.build()
        self.assertEqual(self.store.db.total_changes, before)
        self.assertEqual(result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        with zipfile.ZipFile(path) as zipped:
            contents = b"\n".join(zipped.read(name) for name in zipped.namelist())
            for private in (b"PRIVATE_API_SECRET", b"PRIVATE_LOGIN", b"PRIVATE_FILE_SECRET", b"PRIVATE_CONFIG_KEY"):
                self.assertNotIn(private, contents)
            self.assertNotIn("tables/metadata.jsonl", zipped.namelist())
            self.assertFalse(any(name.startswith("evidence/") for name in zipped.namelist()))
            self.assertEqual(self.jsonl(zipped, "api_calls")[0]["operation"], "account")
            self.assertNotIn("result", self.jsonl(zipped, "api_calls")[0])
            self.assertEqual(self.jsonl(zipped, "batches")[0]["config"]["api_key"], "[redacted]")
            self.assertEqual(self.jsonl(zipped, "reviews")[0]["actor"], "owner")
            self.assertEqual(self.jsonl(zipped, "site_notes")[0]["body"], "Note humaine datée")
            manifest = json.loads(zipped.read("manifest.json"))
            self.assertTrue(manifest["complete"])
            for entry in manifest["files"]:
                self.assertEqual(hashlib.sha256(zipped.read(entry["path"])).hexdigest(), entry["sha256"])
                self.assertEqual(len(zipped.read(entry["path"])), entry["bytes"])

    def test_optional_html_is_a_text_file_but_exposed_php_bodies_and_contexts_are_excluded(self):
        agency = self.store.one("SELECT id FROM organizations LIMIT 1")["id"]
        marker = "PUBLIC_HTML_BODY_MARKER"
        code_marker = "POSSIBLE_PRIVATE_SOURCE_KEY"
        with self.store.transaction():
            task = self.store.enqueue(self.batch, agency, "https://client.example/page/", "client")
            php = self.store.enqueue(self.batch, agency, "https://client.example/source/", "client")
            plain = self.store.enqueue(self.batch, agency, "https://client.example/plain/", "client")
        record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)), html_page(
            "https://client.example/page/", '<h1>Page publique</h1><script>const marker="' + marker + '";</script>', fetched_at=now()))
        for ident, url, mime in ((php, "https://client.example/source/", "text/html"),
                                  (plain, "https://client.example/plain/", "text/plain")):
            record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (ident,)), html_page(
                url, '<?php $password="' + code_marker + '"; ?>', fetched_at=now(), content_type=mime))
        _, default = self.build()
        with zipfile.ZipFile(default) as zipped:
            self.assertNotIn(marker.encode(), b"\n".join(zipped.read(name) for name in zipped.namelist()))
        result, path = self.build({"scope": "all", "include_html": True})
        with zipfile.ZipFile(path) as zipped:
            contents = b"\n".join(zipped.read(name) for name in zipped.namelist())
            self.assertIn(marker.encode(), contents)
            self.assertNotIn(code_marker.encode(), contents)
            self.assertTrue(all(name.endswith(".html.txt") for name in zipped.namelist() if name.startswith("evidence/html/")))
            omitted = [row for row in self.jsonl(zipped, "observations") if row["source_code_body_omitted"]]
            self.assertEqual(len(omitted), 2)
            self.assertTrue(all("omitted" in row["extraction"] for row in omitted))

    def test_site_scope_preserves_publication_ancestors_and_leaves_unrelated_site_out(self):
        _, other_site = additional_parent(self.store, "https://unrelated.example/")
        _, path = self.build({"scope": "site", "site_id": self.site, "include_html": False})
        with zipfile.ZipFile(path) as zipped:
            sites = self.jsonl(zipped, "sites")
            self.assertIn(self.site, [site["id"] for site in sites])
            self.assertNotIn(other_site, [site["id"] for site in sites])
            claims = self.jsonl(zipped, "claims")
            self.assertEqual(len(claims), 1)
            observations = {row["id"] for row in self.jsonl(zipped, "observations")}
            self.assertIn(claims[0]["observation_id"], observations)
            self.assertEqual(len(self.jsonl(zipped, "reviews")), 1)

    def test_campaign_scope_follows_recorded_parent_without_exporting_an_unrelated_campaign(self):
        from wp_public_triage.corpus_expansion import create_plan
        _, unrelated = additional_parent(self.store, "https://other-campaign.example/")
        campaign_id = create_plan(self.store, [{"kind": "grow", "parent": self.batch}])
        _, path = self.build({"scope": "campaign", "campaign_id": campaign_id, "include_html": False})
        with zipfile.ZipFile(path) as zipped:
            ids = {row["id"] for row in self.jsonl(zipped, "sites")}
            self.assertIn(self.site, ids)
            self.assertNotIn(unrelated, ids)
            self.assertIn(self.batch, {row["id"] for row in self.jsonl(zipped, "batches")})

    def test_campaign_discoveries_include_unseeded_results_and_keep_provider_facts(self):
        from wp_public_triage.corpus_expansion import create_plan
        other_batch, _ = additional_parent(self.store, "https://other-campaign.example/")
        facts = {"source": "dataforseo_business_listings", "classification_only": True,
                 "records": [{"title": "Établissement A"}, {"title": "Établissement B"}]}
        first = self.store.add_discovery(self.batch, "dataforseo_business_listings", "exact finite query",
                                         {"url": "https://client.example/", "provider_evidence": facts})
        unseeded = self.store.add_discovery(self.batch, "dataforseo_business_listings", "exact finite query",
                                           {"url": "https://unseeded.example/", "title": "Non encore visité"})
        unrelated = self.store.add_discovery(other_batch, "dataforseo_business_listings", "another query",
                                            {"url": "https://unrelated-discovery.example/"})
        campaign = create_plan(self.store, [{"kind": "grow", "parent": self.batch}])
        _, path = self.build({"scope": "campaign", "campaign_id": campaign, "include_html": False})
        with zipfile.ZipFile(path) as zipped:
            rows = {row["id"]: row for row in self.jsonl(zipped, "discoveries")}
            self.assertEqual(set(rows), {first, unseeded})
            self.assertNotIn(unrelated, rows)
            self.assertEqual(rows[first]["data"]["provider_evidence"], facts)
            self.assertEqual(rows[first]["source"], "dataforseo_business_listings")
            self.assertEqual(rows[first]["query"], "exact finite query")
            self.assertEqual(rows[first]["observed_at"], self.store.one(
                "SELECT observed_at FROM discoveries WHERE id=?", (first,))["observed_at"])

    def test_site_discoveries_keep_exact_edges_ancestors_and_url_origins_without_shared_batch_noise(self):
        source = self.store.one("SELECT * FROM tasks WHERE batch_id=? AND kind='agency'", (self.batch,))
        ancestor = self.store.add_discovery(self.batch, "dataforseo", "agency search",
                                            {"url": "https://source-alias.example/official/"})
        with self.store.transaction():
            self.store.enqueue(self.batch, source["agency_id"], source["url"], "agency", discovery_id=ancestor)
        direct = self.store.add_discovery(self.batch, "dataforseo_business_listings", "category search",
                                          {"url": "https://client.example/contact/"})
        shared_noise = self.store.add_discovery(self.batch, "dataforseo_business_listings", "category search",
                                                {"url": "https://unrelated-in-same-batch.example/"})
        other_batch, _ = additional_parent(self.store, "https://another-client.example/")
        another_origin = self.store.add_discovery(other_batch, "dataforseo_domains_by_technology", "technology search",
                                                  {"url": "https://client.example/"})
        unrelated = self.store.add_discovery(other_batch, "dataforseo_domains_by_technology", "technology search",
                                             {"url": "https://unrelated-in-other-batch.example/"})
        _, path = self.build({"scope": "site", "site_id": self.site, "include_html": False})
        with zipfile.ZipFile(path) as zipped:
            rows = self.jsonl(zipped, "discoveries")
            self.assertEqual({row["id"] for row in rows}, {ancestor, direct, another_origin})
            self.assertNotIn(shared_noise, {row["id"] for row in rows})
            self.assertNotIn(unrelated, {row["id"] for row in rows})
            self.assertTrue({row["batch_id"] for row in rows}.issubset(
                {row["id"] for row in self.jsonl(zipped, "batches")}))
            contents = b"\n".join(zipped.read(name) for name in zipped.namelist())
            self.assertNotIn(b"PRIVATE_API_SECRET", contents)
            self.assertTrue(all("result" not in call for call in self.jsonl(zipped, "api_calls")))

    def test_site_with_no_visit_keeps_its_discovery_without_exporting_batch_peers(self):
        with self.store.transaction():
            site = self.store.site("https://discovered-only.example/")
        selected = self.store.add_discovery(self.batch, "dataforseo_domains_by_technology", "technology search",
                                            {"url": "https://discovered-only.example/"})
        self.store.add_discovery(self.batch, "dataforseo_domains_by_technology", "technology search",
                                 {"url": "https://other-discovered-only.example/"})
        _, path = self.build({"scope": "site", "site_id": site, "include_html": False})
        with zipfile.ZipFile(path) as zipped:
            self.assertEqual({row["id"] for row in self.jsonl(zipped, "discoveries")}, {selected})
            self.assertEqual({row["id"] for row in self.jsonl(zipped, "batches")}, {self.batch})
            self.assertEqual(self.jsonl(zipped, "tasks"), [])
            self.assertEqual(self.jsonl(zipped, "observations"), [])

    def test_size_cap_leaves_no_published_archive_or_partial_file(self):
        with self.assertRaises(ValueError):
            self.build(max_bytes=10)
        directory = self.path.parent / "exports" / "agent-bundles"
        self.assertEqual(list(directory.iterdir()), [])

    def test_unsafe_export_directory_is_not_followed(self):
        outside = self.path.parent / "outside"
        outside.mkdir()
        (self.path.parent / "exports").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(list(outside.iterdir()), [])

    def test_download_requires_completed_export_and_does_not_follow_archive_symlink(self):
        job = create_export(self.store, {"scope": "all"})
        with self.assertRaises(ValueError):
            with open_download(self.path, job["id"]):
                pass
        result = build_analysis_archive(self.store, job["id"], job["payload"])
        with self.store.transaction():
            job.update(state="complete", result={"state": "complete", **result})
            _save(self.store, job)
        with open_download(self.path, job["id"]) as (stream, metadata):
            self.assertEqual(stream.read(2), b"PK")
            self.assertEqual(metadata["bytes"], result["bytes"])
        archive = self.path.parent / "exports" / "agent-bundles" / result["filename"]
        archive.unlink()
        outside = self.path.parent / "private"
        outside.write_text("DO_NOT_READ")
        archive.symlink_to(outside)
        with self.assertRaises((ValueError, OSError)):
            with open_download(self.path, job["id"]):
                self.fail("Symlink should not be followed")
        with self.assertRaises(ValueError):
            with open_download(self.path, "../private"):
                self.fail("Traversal should not be followed")

    def test_csv_neutralizes_a_spreadsheet_formula_even_in_an_untrusted_import(self):
        with self.store.transaction():
            self.store.db.execute("INSERT INTO sites(identity_key,first_seen) VALUES (?,?)", ('=HYPERLINK("bad")', now()))
        _, path = self.build()
        with zipfile.ZipFile(path) as zipped:
            rows = list(csv.reader(io.StringIO(zipped.read("sites.csv").decode())))
            self.assertTrue(any(row[1].startswith("'=HYPERLINK") for row in rows[1:]))

    def test_export_reads_committed_state_during_an_active_writer(self):
        self.store.db.execute("BEGIN IMMEDIATE")
        self.store.db.execute("INSERT INTO site_notes(site_id,body,actor,created_at) VALUES (?,?,?,?)",
                              (self.site, "UNCOMMITTED_NOTE", "owner", now()))
        try:
            _, path = self.build()
            with zipfile.ZipFile(path) as zipped:
                notes = self.jsonl(zipped, "site_notes")
                self.assertFalse(any(note["body"] == "UNCOMMITTED_NOTE" for note in notes))
        finally:
            self.store.db.rollback()


if __name__ == "__main__":
    unittest.main()
