"""Review classification stays separate from counter, evidence and outreach."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.incident_priorities import classify_case, incident_catalog
from wp_public_triage.pipeline import configuration
from wp_public_triage.storage import Store, dumps


NOW = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
DATE = (NOW - timedelta(hours=1)).isoformat()
SITE = "https://client.example"


def finding(code, status=None, text=None):
    proof = []
    if status is not None:
        proof.append({"kind": "http_status", "locator": "response/status", "value": str(status)})
    if text is not None:
        proof.append({"kind": "visible_php_diagnostic", "locator": "line:2:0/b", "value": text})
    return {"code": code, "summary": "Stored observed fact", "evidence": proof}


def case(*findings, sid=1, date=DATE):
    return {"canonical_site_id": sid, "site_ids": [sid], "sites": [SITE], "roles": ["client"],
            "wordpress": [{"site_id": sid, "state": "current_detected",
                           "proof": {"observation_id": 1, "observed_at": DATE, "url": SITE + "/"}}],
            "signals": [{"site_id": sid, "url": SITE + "/contact/", "observation_id": 7,
                         "observed_at": date, "channel": "path_check", "findings": list(findings)}]}


class IncidentClassificationTests(unittest.TestCase):
    def test_missing_contact_or_quote_stays_low_priority_without_changing_proofs(self):
        value = case(finding("http_page_missing", 404))
        value["signals"][0]["link_proofs"] = [{"evidence": {"kind": "published_internal_link", "anchor": "Demander un devis"}}]
        original = deepcopy(value)
        result = classify_case(value)
        self.assertEqual(result["group"], "minor_404")
        self.assertFalse(result["outreach_candidate"])
        self.assertEqual(result["counts"]["missing_pages"], 1)
        self.assertEqual(value, original)

    def test_500_or_php_takes_priority_over_missing_links(self):
        for extra in (finding("http_server_error", 500),
                      finding("php_runtime_error", text="Fatal error: Uncaught Error in /srv/theme.php on line 2"),
                      finding("php_runtime_error", text="Warning: Undefined array key id in /srv/theme.php on line 2")):
            with self.subTest(extra=extra):
                result = classify_case(case(finding("http_page_missing", 404), extra))
                self.assertEqual(result["group"], "priority")
                self.assertEqual(result["counts"]["missing_pages"], 1)
                self.assertFalse(result["outreach_candidate"])

    def test_native_php_warnings_remain_distinct_from_fatal_errors_and_source(self):
        warning = classify_case(case(finding("php_runtime_error", text="Warning: Undefined array key id in /srv/theme.php on line 2")))
        fatal = classify_case(case(finding("php_runtime_error", text="Parse error: syntax error in /srv/theme.php on line 2")))
        source = classify_case(case(finding("php_source_exposed")))
        self.assertEqual((warning["counts"]["php_warnings"], warning["counts"]["php_fatal"]), (1, 0))
        self.assertEqual((fatal["counts"]["php_fatal"], fatal["counts"]["php_warnings"]), (1, 0))
        self.assertEqual(source["counts"]["source_code"], 1)

    def test_non_php_runtime_message_does_not_become_a_php_diagnostic(self):
        result = classify_case(case(finding("blank_page_with_local_js_exception")))
        self.assertEqual(result["group"], "priority")
        self.assertEqual(result["counts"]["runtime_errors"], 1)
        self.assertEqual(result["counts"]["php_runtime"], 0)

    def test_browser_main_document_status_is_corrobated_not_inferred_from_summary(self):
        value = finding("main_document_http_error")
        value["evidence"] = [{"kind": "main_document_http_status", "status": 503, "url": SITE + "/"}]
        self.assertEqual(classify_case(case(value))["group"], "priority")
        value["evidence"][0]["status"] = 404
        self.assertEqual(classify_case(case(value))["group"], "minor_404")
        value["evidence"] = []
        value["summary"] = "500 Internal server error"
        self.assertEqual(classify_case(case(value))["group"], "unknown")

    def test_soft_500_is_distinct_from_soft_404(self):
        for text, group in (("404 Page non trouvée", "minor_404"), ("Page introuvable", "minor_404"),
                            ("404 Page not found - Service Unavailable Studio", "minor_404"),
                            ("500 Internal Server Error", "priority"), ("Service unavailable", "priority")):
            with self.subTest(text=text):
                value = finding("declared_error_page")
                value["evidence"] = [{"kind": "heading", "value": text, "locator": "h1"}]
                self.assertEqual(classify_case(case(value))["group"], group)

    def test_http_refusal_or_collector_error_does_not_become_server_error(self):
        for code in ("collection_error", "blocked", "http_server_error"):
            value = finding(code, 403)
            value["summary"] = "Upstream 500 may be involved"
            self.assertEqual(classify_case(case(value))["group"], "unknown")

    def test_redirect_and_hidden_content_are_reviews_without_compromise_verdict(self):
        for code in ("external_http_redirect", "external_main_navigation_requested", "hidden_external_link_cluster", "defacement_claim"):
            with self.subTest(code=code):
                value = classify_case(case(finding(code), finding("http_page_missing", 404)))
                self.assertEqual(value["group"], "review")
                self.assertFalse(value["outreach_candidate"])
                self.assertNotIn("compromised", value)

    def test_maintenance_message_and_proven_503_are_separate_but_unexplained_503_is_priority(self):
        self.assertEqual(classify_case(case(finding("maintenance_message")))["group"], "maintenance")
        value = case(finding("http_server_error", 503))
        value.update(only_declared_maintenance=True, maintenance_declarations=[{"declaration": {"text": "Site en maintenance"}}])
        self.assertEqual(classify_case(value)["group"], "priority")
        value["maintenance_declarations"] = [{"version": "declared-maintenance-1", "kind": "declared_maintenance",
            "body_sha_verified": True, "status": 503, "observation_id": 7, "channel": "path_check",
            "url": SITE + "/contact/", "source_url": SITE + "/contact/", "observed_at": DATE,
            "sha256": "a" * 64, "declaration": {"text": "Site en maintenance"}}]
        self.assertEqual(classify_case(value)["group"], "maintenance")
        value["signals"][0]["findings"].append(finding("php_runtime_error", text="Fatal error: exception"))
        self.assertEqual(classify_case(value)["group"], "priority")

    def test_unrelated_quotes_or_version_numbers_are_not_new_detectors(self):
        value = case(finding("unrecognised", text="<?php Fatal error: sample; WordPress 5.00; casino; 404"))
        self.assertEqual(classify_case(value)["group"], "unknown")
        self.assertEqual(classify_case(case())["group"], "unknown")


class IncidentCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "triage.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.report_path = self.path.parent / "exports/repairs/repairs.json"
        self.report_path.parent.mkdir(parents=True)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def save(self, cases, **extra):
        self.report_path.write_text(dumps({"generated_at": NOW.isoformat(), "max_age_hours": 48, "sites": cases,
                                           "eligible_wordpress_site_ids": [], **extra}))

    def observation(self, *, url=SITE + "/", cms="WordPress", date=DATE, redirect=None):
        with self.store.transaction():
            batch = self.store.create_batch(configuration(), source="import")
            sid = self.store.site(url)
            agency = self.store.agency(url, "Fixture")
            task = self.store.enqueue(batch, agency, url, "client")
            cursor = self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                (task, date, '{"text":"RAW HTML MUST NOT BE LOADED"}', "{}", (NOW + timedelta(days=30)).isoformat()))
            oid = cursor.lastrowid
            if cms:
                value = {"cms": {"state": "detected", "name": cms, "evidence": [{"kind": "generator", "value": cms}]}}
                self.store.db.execute("INSERT INTO technical_analyses(observation_id,analyzer_version,analyzed_at,result_json) VALUES (?,?,?,?)",
                    (oid, "technology-3", date, dumps(value)))
            if redirect:
                self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)",
                    (sid, oid, url, redirect, 302))
        return sid, oid, agency, task

    def test_catalog_groups_and_pagination_are_readonly_without_page_bodies(self):
        values = [case(finding("http_server_error", 500), sid=1), case(finding("http_page_missing", 404), sid=2),
                  case(finding("php_runtime_error", text="Warning: Undefined key in /srv/file.php on line 1"), sid=3)]
        self.save(values)
        before = self.store.db.total_changes
        real_rows, real_one = self.store.rows, self.store.one
        def guard(method):
            def read(sql, *args):
                self.assertNotIn("page_json", sql)
                return method(sql, *args)
            return read
        with patch.object(self.store, "rows", side_effect=guard(real_rows)), patch.object(self.store, "one", side_effect=guard(real_one)):
            page = incident_catalog(self.store, limit=1, as_of=NOW)
            second = incident_catalog(self.store, limit=1, offset=page["next_offset"], as_of=NOW)
            minor = incident_catalog(self.store, group="minor_404", as_of=NOW)
        self.assertEqual(page["counts"]["priority"], 2)
        self.assertEqual(page["counts"]["minor_404"], 1)
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["next_offset"], 1)
        self.assertNotEqual(page["cases"][0]["canonical_site_id"], second["cases"][0]["canonical_site_id"])
        self.assertEqual(minor["total"], 1)
        self.assertFalse(minor["raw_html_included"])
        self.assertEqual(self.store.db.total_changes, before)

    def test_unknown_wordpress_proof_is_not_promoted_to_priority(self):
        value = case(finding("http_server_error", 500))
        value["wordpress"] = [{"state": "probable", "proof": {"observation_id": 1, "observed_at": DATE}}]
        self.save([value])
        result = incident_catalog(self.store, as_of=NOW)
        self.assertEqual(result["counts"]["unknown"], 1)
        self.assertEqual(result["cases"][0]["classification"]["group"], "unknown")

    def test_expired_or_future_signals_do_not_remain_current_incidents(self):
        self.save([case(finding("http_server_error", 500), date=(NOW - timedelta(hours=49)).isoformat()),
                   case(finding("http_page_missing", 404), sid=2, date=(NOW + timedelta(seconds=1)).isoformat())])
        result = incident_catalog(self.store, as_of=NOW)
        self.assertTrue(result["available"])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["max_age_hours"], 48)

    def test_current_external_root_redirect_is_a_separate_review_with_dated_wp_proof(self):
        sid, _, _, _ = self.observation()
        _, oid, _, _ = self.observation(cms=None, date=(NOW - timedelta(minutes=10)).isoformat(), redirect="https://new-brand.example/")
        self.save([], eligible_wordpress_site_ids=[sid])
        before = self.store.db.total_changes
        result = incident_catalog(self.store, group="review", as_of=NOW)
        self.assertEqual(result["strict_report_count"], 0)
        self.assertEqual(result["outside_strict_count"], 1)
        self.assertEqual(result["total"], 1)
        value = result["cases"][0]
        self.assertFalse(value["included_in_strict_report"])
        self.assertEqual(value["origin"], "redirect_review")
        self.assertEqual(value["signals"][0]["observation_id"], oid)
        self.assertEqual(value["wordpress"][0]["state"], "historical_detected")
        self.assertIn("légitimité", value["signals"][0]["findings"][0]["summary"])
        self.assertEqual(self.store.db.total_changes, before)

    def test_later_response_or_other_cms_suppresses_a_previous_redirect_review(self):
        sid, _, _, _ = self.observation()
        self.observation(cms=None, date=(NOW - timedelta(minutes=20)).isoformat(), redirect="https://new.example/")
        self.observation(cms=None, date=(NOW - timedelta(minutes=10)).isoformat())
        self.save([], eligible_wordpress_site_ids=[sid])
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["outside_strict_count"], 0)
        self.observation(cms="Drupal", date=(NOW - timedelta(minutes=5)).isoformat(), redirect="https://latest.example/")
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["outside_strict_count"], 0)

    def test_redirect_without_known_wp_or_on_nonroot_or_www_change_is_not_an_incident(self):
        sid, _, _, _ = self.observation(cms=None, redirect="https://new.example/")
        self.save([], eligible_wordpress_site_ids=[sid])
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["total"], 0)
        self.observation(date=(NOW - timedelta(minutes=10)).isoformat(), redirect="https://www.client.example/")
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["total"], 0)
        self.observation(url=SITE + "/booking/", date=(NOW - timedelta(minutes=5)).isoformat(), redirect="https://booking.example/")
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["total"], 0)

    def test_human_rejection_is_not_reintroduced_by_a_saved_report_or_redirect(self):
        sid, oid, agency, _ = self.observation()
        with self.store.transaction():
            relation = self.store.claim(agency, oid, {"url": SITE + "/", "state": "candidate"})
        self.store.review(relation, "rejected", "Not a commercial prospect", actor="owner")
        self.observation(cms=None, date=(NOW - timedelta(minutes=10)).isoformat(), redirect="https://new.example/")
        self.save([case(finding("http_server_error", 500), sid=sid)], eligible_wordpress_site_ids=[sid])
        result = incident_catalog(self.store, as_of=NOW)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["outside_strict_count"], 0)

    def test_human_exclusion_propagates_only_through_an_already_proved_root_alias(self):
        sid, oid, agency, _ = self.observation()
        alias_site = "https://www.client.example"
        other_id, _, _, _ = self.observation(url=alias_site + "/")
        with self.store.transaction():
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,?)",
                (sid, oid, SITE + "/", alias_site + "/", 301))
            relation = self.store.claim(agency, oid, {"url": alias_site + "/", "state": "candidate"})
        self.store.review(relation, "rejected", "Alias reviewed by owner", actor="owner")
        self.save([case(finding("http_server_error", 500), sid=sid)], eligible_wordpress_site_ids=[sid, other_id])
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["total"], 0)

    def test_future_cms_proof_is_not_promoted(self):
        value = case(finding("http_server_error", 500))
        value["wordpress"][0]["proof"]["observed_at"] = (NOW + timedelta(days=1)).isoformat()
        self.save([value])
        self.assertEqual(incident_catalog(self.store, as_of=NOW)["cases"][0]["classification"]["group"], "unknown")

    def test_symlink_or_oversized_or_corrupt_report_stays_unavailable(self):
        secret = self.path.parent / "private.txt"
        secret.write_text("not-a-report")
        self.report_path.symlink_to(secret)
        self.assertFalse(incident_catalog(self.store, as_of=NOW)["available"])
        self.report_path.unlink()
        self.report_path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
        self.assertFalse(incident_catalog(self.store, as_of=NOW)["available"])
        for value in ("{", dumps({"generated_at": DATE, "sites": [None]}), dumps({"generated_at": DATE, "sites": [], "repair_presentation": []})):
            self.report_path.write_text(value)
            self.assertFalse(incident_catalog(self.store, as_of=NOW)["available"])

    def test_invalid_pagination_or_group_is_rejected(self):
        for kwargs in ({"group": "urgent"}, {"limit": True}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                incident_catalog(self.store, as_of=NOW, **kwargs)


if __name__ == "__main__":
    unittest.main()
