"""Synthetic provider responses only: no account credentials and no API traffic."""
import base64
from decimal import Decimal
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import dataforseo as dfs


def response(*, cost="0.002", result=None, task_status=20000):
    return {"status_code": 20000, "cost": cost, "tasks": [{
        "id": "fixture-task", "status_code": task_status, "cost": cost,
        "result": result if result is not None else [{"datetime": "2026-11-20 00:00:00 +00:00", "items": [
            {"type": "organic", "url": "https://agency.example/prestation?lang=fr", "rank_group": 1,
             "title": "Agence", "description": "Offre à qualifier"},
            {"type": "paid", "url": "https://advert.example/", "rank_group": 1},
        ]}]}]}


STANDARD_ID = "11201830-1234-0066-0000-123456abcdef"


def standard_response(status=20000, *, reported="0", task_cost="0.0006", results=None):
    return {"status_code": 20000, "cost": reported, "tasks": [{
        "id": STANDARD_ID, "status_code": status, "cost": task_cost,
        "result": results,
    }]}


class CredentialTests(unittest.TestCase):
    def test_inert_quotes_environment_override_and_redacted_repr(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials"
            path.write_text('DATAFORSEO_LOGIN="fixture@example.invalid"\nDATAFORSEO_PASSWORD=\'$(touch should-not-exist)\'\n')
            credentials = dfs.load_credentials(path, environ={})
            self.assertEqual(credentials.password, "$(touch should-not-exist)")
            self.assertEqual(repr(credentials), "Credentials(<redacted>)")
            overridden = dfs.load_credentials(path, environ={"DATAFORSEO_PASSWORD": "environment-password"})
            self.assertEqual(overridden.password, "environment-password")
            self.assertFalse((Path.cwd() / "should-not-exist").exists())

    def test_missing_credentials_duplicate_keys_and_unmatched_quotes_fail_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credentials"
            for content in ("", "DATAFORSEO_LOGIN=a\nDATAFORSEO_LOGIN=b\nDATAFORSEO_PASSWORD=secret", 'DATAFORSEO_LOGIN=a\nDATAFORSEO_PASSWORD="secret'):
                path.write_text(content)
                with self.subTest(content=content), self.assertRaises(dfs.ProviderError) as caught:
                    dfs.load_credentials(path, environ={})
                self.assertNotIn("secret", str(caught.exception))

    def test_environment_only_credentials_and_control_chars(self):
        credentials = dfs.load_credentials("/nonexistent/provider-test-env", environ={
            "DATAFORSEO_LOGIN": "fixture-login", "DATAFORSEO_PASSWORD": "fixture-password"})
        self.assertEqual(credentials.login, "fixture-login")
        with self.assertRaises(dfs.ProviderError):
            dfs.load_credentials("/nonexistent/provider-test-env", environ={
                "DATAFORSEO_LOGIN": "bad:login", "DATAFORSEO_PASSWORD": "password"})


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.credentials = dfs.Credentials("fixture-login", "fixture-password")
        self.client = dfs.DataForSEOClient(self.credentials)

    def test_search_fixed_cost_payload_and_organic_only_preserving_exact_url(self):
        with patch.object(self.client, "_request", return_value=response()) as call:
            result = self.client.search("agence WordPress", city="Lyon")
        method, path, payload = call.call_args.args
        self.assertEqual((method, path), ("POST", dfs.SEARCH_PATH))
        self.assertEqual(payload, [{"keyword": "agence WordPress Lyon", "location_name": "France",
                                   "language_code": "fr", "device": "desktop", "depth": 10}])
        self.assertEqual(result["cost_usd"], "0.002")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["url"], "https://agency.example/prestation?lang=fr")
        self.assertEqual(result["request_id"], "fixture-task")

    def test_paid_operators_and_invalid_parameters_are_rejected_before_request(self):
        with patch.object(self.client, "_request") as call:
            for query in ("site:agency.example WordPress", "inurl:portfolio", "", "WordPress\nLyon"):
                with self.subTest(query=query), self.assertRaises(dfs.ProviderError):
                    self.client.search(query)
            call.assert_not_called()

    def test_literal_keyword_is_opt_in_with_unchanged_country_language_and_operator_guard(self):
        query = '"Undefined array key" "wp-content"'
        literal = self.client._search_payload(query, 'France', 'France', 'fr', append_city=False)
        self.assertEqual(literal, [{'keyword': query, 'location_name': 'France', 'language_code': 'fr',
                                    'device': 'desktop', 'depth': 10}])
        self.assertEqual(self.client._search_payload(query, 'France', 'France', 'fr')[0]['keyword'], query + ' France')
        self.assertEqual(self.client._search_payload('France France', 'France', 'France', 'fr')[0]['keyword'], 'France France')
        with patch.object(self.client, '_request', return_value=response()) as call:
            self.client.search(query, city='France', append_city=False)
        self.assertEqual(call.call_args.args[2], literal)
        with patch.object(self.client, '_request') as call:
            for invalid in (None, 0, 1, 'false', [], {}):
                for method in (self.client.search, self.client.submit_search):
                    with self.subTest(value=invalid, method=method.__name__), self.assertRaises(dfs.ProviderError):
                        method(query, append_city=invalid)
            for invalid in ('site:example.org', 'inurl:contact', '"Warning: Undefined array key" "wp-content"', 'x' * 513):
                with self.subTest(query=invalid), self.assertRaises(dfs.ProviderError):
                    self.client.submit_search(invalid, append_city=False)
            call.assert_not_called()

    def test_200_http_does_not_make_a_failed_task_successful(self):
        with patch.object(self.client, "_request", return_value=response(cost="0", task_status=40203)):
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.search("agence WordPress Lyon")
            self.assertEqual(caught.exception.reported_cost, "0")
            self.assertFalse(caught.exception.indeterminate)

    def test_cost_missing_invalid_excessive_and_inconsistent_are_never_ignored(self):
        cases = []
        missing = response(); missing.pop("cost"); cases.append(missing)
        for amount in (None, True, "NaN", "Infinity", "-1", "0.01"):
            cases.append(response(cost=amount))
        inconsistent = response(); inconsistent["tasks"][0]["cost"] = "0.004"; cases.append(inconsistent)
        for document in cases:
            with self.subTest(document=document), patch.object(self.client, "_request", return_value=document):
                with self.assertRaises(dfs.ProviderError):
                    self.client.search("agence WordPress Lyon")

    def test_account_returns_balance_and_limits_without_login_or_arbitrary_fields(self):
        account = response(cost="0", result=[{
            "login": "fixture-login", "password": "fixture-password", "personal": "do-not-export",
            "money": {"balance": "1.0", "limits": {"day": {"total": Decimal("0.1")}}},
            "rates": {"limits": {"minute": {"total": 10000}}},
        }])
        with patch.object(self.client, "_request", return_value=account):
            result = self.client.account()
        self.assertEqual(result["balance_usd"], "1.0")
        serialized = json.dumps(result)
        for forbidden in ("fixture-login", "fixture-password", "do-not-export", "personal"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(result["cost_limits"]["day"]["total"], "0.1")

    def test_provider_echoed_credentials_are_redacted_from_search_output(self):
        document = response()
        document["tasks"][0]["result"][0]["items"][0]["title"] = "fixture-password fixture-login"
        with patch.object(self.client, "_request", return_value=document):
            result = self.client.search("agence WordPress Lyon")
        serialized = json.dumps(result)
        self.assertNotIn("fixture-password", serialized)
        self.assertNotIn("fixture-login", serialized)

    def test_non_http_or_credential_urls_are_not_candidates(self):
        document = response(result=[{"items": [{"type": "organic", "url": url} for url in (
            "javascript:alert(1)", "https://user:password@example.invalid/", "https://example.invalid/\nbad")]}])
        with patch.object(self.client, "_request", return_value=document):
            self.assertEqual(self.client.search("agence WordPress Lyon")["items"], [])

    def test_no_search_results_is_an_empty_observation_with_its_reported_cost(self):
        document = response(task_status=40102, result=[{"items": None, "keyword": "rare query"}])
        with patch.object(self.client, "_request", return_value=document):
            result = self.client.search("rare query")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["provider_status_code"], 40102)
        self.assertEqual(result["cost_usd"], "0.002")


class StandardTests(unittest.TestCase):
    def setUp(self):
        self.client = dfs.DataForSEOClient(dfs.Credentials("fixture-login", "fixture-password"))

    def test_submit_only_creates_one_normal_priority_task_and_preserves_task_id(self):
        document = standard_response(20100, reported="0.0006")
        with patch.object(self.client, "_request", return_value=document) as call:
            result = self.client.submit_search("agence WordPress")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args, ("POST", dfs.TASK_POST_PATH, [{
            "keyword": "agence WordPress Lyon", "location_name": "France", "language_code": "fr",
            "device": "desktop", "depth": 10, "priority": 1, "resolve_goto_urls": True,
        }]))
        self.assertEqual(result["state"], "submitted")
        self.assertEqual(result["task_id"], STANDARD_ID)
        self.assertEqual(result["cost_usd"], "0.0006")
        self.assertEqual(result["payload"]["request"][0]["priority"], 1)

    def test_literal_standard_wire_matches_preflight_without_new_paid_options(self):
        query = '"Undefined array key" "wp-content"'
        preflight = self.client._search_payload(query, 'France', 'France', 'fr', append_city=False)[0]
        with patch.object(self.client, '_request', return_value=standard_response(20100, reported='0.0006')) as call:
            result = self.client.submit_search(query, city='France', append_city=False)
        self.assertEqual(call.call_args.args, ('POST', dfs.TASK_POST_PATH,
                                              [{**preflight, 'priority': 1, 'resolve_goto_urls': True}]))
        self.assertEqual(result['cost_usd'], '0.0006')

    def test_fixed_fr_preset_has_exact_wire_and_a_scoped_three_milli_cap(self):
        query, preset = dfs.FIXED_FR_QUERY, dfs.FIXED_FR_PRESET
        preflight = self.client._search_payload(query, 'France', 'France', 'fr', append_city=False, preset=preset)[0]
        for cost in ('0.0006', '0.003'):
            with self.subTest(cost=cost), patch.object(self.client, '_request', return_value=standard_response(20100, reported=cost, task_cost=cost)) as call:
                result = self.client.submit_search(query, city='France', append_city=False, preset=preset)
            self.assertEqual(call.call_args.args, ('POST', dfs.TASK_POST_PATH,
                                                  [{**preflight, 'priority': 1, 'resolve_goto_urls': True}]))
            self.assertEqual(preflight['keyword'], '"Undefined array key" "wp-content" site:.fr')
            self.assertEqual(result['cost_usd'], cost)
        with patch.object(self.client, '_request', return_value=standard_response(20100, reported='0.0031', task_cost='0.0031')):
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.submit_search(query, city='France', append_city=False, preset=preset)
        self.assertEqual(caught.exception.reported_cost, '0.0031')
        document = standard_response(20100, reported='0.003', task_cost='0.003')
        document['tasks'][0]['data'] = {'keyword': 'unrelated query'}
        with patch.object(self.client, '_request', return_value=document), self.assertRaises(dfs.ProviderError) as caught:
            self.client.submit_search(query, city='France', append_city=False, preset=preset)
        self.assertTrue(caught.exception.indeterminate)
        # The historical POST cap also remains 600 without the explicit preset.
        with patch.object(self.client, '_request', return_value=standard_response(20100, reported='0.003', task_cost='0.003')):
            with self.assertRaises(dfs.ProviderError):
                self.client.submit_search('agence WordPress')
        with patch.object(self.client, '_request') as call:
            for changed, options in ((query, {'append_city': False}),
                                     (query, {'append_city': True, 'preset': preset}),
                                     (query + ' -site:github.com', {'append_city': False, 'preset': preset}),
                                     ('"Undefined array key" "wp-content" site:.com', {'append_city': False, 'preset': preset}),
                                     (query, {'append_city': False, 'preset': 'arbitrary'})):
                with self.subTest(query=changed, options=options), self.assertRaises(dfs.ProviderError):
                    self.client.submit_search(changed, **options)
            call.assert_not_called()

    def test_fixed_fr_get_caps_original_cost_and_checks_available_keyword_without_rebilling(self):
        preset, query = dfs.FIXED_FR_PRESET, dfs.FIXED_FR_QUERY
        for top_cost in ('0', '0.003'):
            document = standard_response(reported=top_cost, task_cost='0.003', results=[{'keyword': query, 'items': []}])
            document['tasks'][0]['data'] = {'keyword': query}
            with self.subTest(top_cost=top_cost), patch.object(self.client, '_request', return_value=document):
                result = self.client.get_search(STANDARD_ID, preset=preset)
            self.assertEqual((result['cost_usd'], result['task_cost_usd']), ('0', '0.003'))
        for original_cost, keyword in (('0.0031', query), ('0.003', query + ' site:.com')):
            document = standard_response(task_cost=original_cost, results=[{'keyword': keyword, 'items': []}])
            with self.subTest(cost=original_cost, keyword=keyword), patch.object(self.client, '_request', return_value=document), self.assertRaises(dfs.ProviderError):
                self.client.get_search(STANDARD_ID, preset=preset)
        document = standard_response(task_cost='0.003', results=[{'items': []}])
        document['tasks'][0]['data'] = {'keyword': 'unrelated query'}
        with patch.object(self.client, '_request', return_value=document), self.assertRaises(dfs.ProviderError):
            self.client.get_search(STANDARD_ID, preset=preset)
        # The historical retrieval cap is never raised for calls without preset.
        with patch.object(self.client, '_request', return_value=standard_response(task_cost='0.003', results=[{'items': []}])):
            self.assertEqual(self.client.get_search(STANDARD_ID, preset=preset)['cost_usd'], '0')
            with self.assertRaises(dfs.ProviderError):
                self.client.get_search(STANDARD_ID)

    def test_submission_without_a_usable_id_is_indeterminate_and_not_polled(self):
        document = standard_response(20100, reported="0.0006")
        document["tasks"][0]["id"] = "missing-or-bad"
        with patch.object(self.client, "_request", return_value=document) as call:
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.submit_search("agence WordPress Lyon")
        self.assertTrue(caught.exception.indeterminate)
        self.assertEqual(caught.exception.reported_cost, "0.0006")
        self.assertEqual(call.call_count, 1)

    def test_pending_retrieval_is_free_and_does_not_poll_automatically(self):
        for code in (40601, 40602):
            with self.subTest(code=code), patch.object(self.client, "_request", return_value=standard_response(code, task_cost="0")) as call:
                result = self.client.get_search(STANDARD_ID)
            self.assertEqual(result["state"], "pending")
            self.assertEqual(result["cost_usd"], "0")
            self.assertEqual(result["provider_status_code"], code)
            self.assertEqual(call.call_count, 1)

    def test_retrieval_never_counts_original_task_cost_as_another_charge(self):
        items = [{"type": "organic", "url": "https://agency.example/work?lang=fr", "rank_group": 1,
                  "domain": "agency.example", "breadcrumb": "https://agency.example › work"}]
        for top_cost in ("0", "0.0006"):
            document = standard_response(reported=top_cost, results=[{"items": items}])
            with self.subTest(top_cost=top_cost), patch.object(self.client, "_request", return_value=document):
                result = self.client.get_search(STANDARD_ID)
            self.assertEqual(result["state"], "done")
            self.assertEqual(result["cost_usd"], "0")
            self.assertEqual(result["task_cost_usd"], "0.0006")
            self.assertEqual(result["provider_reported_cost"], top_cost)
            self.assertEqual(result["items"][0]["domain"], "agency.example")
            self.assertEqual(result["items"][0]["breadcrumb"], items[0]["breadcrumb"])

    def test_goto_result_is_kept_unresolved_and_never_changed_using_domain_or_breadcrumb(self):
        wrapped = "https://google.com/goto?url=opaque&gsessionid=fixture"
        document = standard_response(results=[{"items": [{"type": "organic", "url": wrapped,
                    "domain": "agency.example", "breadcrumb": "https://agency.example › wordpress"}]}])
        with patch.object(self.client, "_request", return_value=document) as call:
            result = self.client.get_search(STANDARD_ID)
        self.assertEqual(result["items"][0]["url"], wrapped)
        self.assertEqual(result["items"][0]["resolution_state"], "unresolved_redirect")
        self.assertEqual(call.call_count, 1)

    def test_invalid_task_id_never_builds_a_dynamic_request(self):
        with patch.object(self.client, "_request") as call:
            for invalid in ("https://evil.example", STANDARD_ID + "?resolve=true", "../other", "", None):
                with self.subTest(invalid=invalid), self.assertRaises(dfs.ProviderError):
                    self.client.get_search(invalid)
        call.assert_not_called()
        with patch.object(dfs.http.client, "HTTPSConnection") as connection:
            for path in (dfs.TASK_GET_PREFIX + "../other", dfs.TASK_GET_PREFIX + STANDARD_ID + "?bad=1"):
                with self.assertRaises(dfs.ProviderError):
                    dfs._http_request(self.client.credentials, "GET", path, None, 1)
        connection.assert_not_called()

    def test_unexpected_status_identity_or_cost_is_an_error_with_safe_code(self):
        for document in (standard_response(40203), standard_response(reported="0.002")):
            with self.subTest(document=document), patch.object(self.client, "_request", return_value=document):
                with self.assertRaises(dfs.ProviderError) as caught:
                    self.client.get_search(STANDARD_ID)
            self.assertEqual(caught.exception.reported_cost, "0")
        document = standard_response(40203)
        document["tasks"][0]["status_message"] = "fixture-password"
        with patch.object(self.client, "_request", return_value=document):
            with self.assertRaises(dfs.ProviderError) as caught:
                self.client.get_search(STANDARD_ID)
        self.assertIn("40203", str(caught.exception))
        self.assertNotIn("fixture-password", str(caught.exception))
        document["tasks"][0]["id"] = "11201830-9999-0066-0000-123456abcdef"
        with patch.object(self.client, "_request", return_value=document):
            with self.assertRaises(dfs.ProviderError):
                self.client.get_search(STANDARD_ID)

    def test_ready_list_returns_ids_without_following_provider_endpoint_urls(self):
        ready = [{"id": STANDARD_ID, "endpoint_advanced": "https://evil.example/ignored"}]
        document = standard_response(task_cost="0", results=ready)
        with patch.object(self.client, "_request", return_value=document) as call:
            result = self.client.pending_tasks_ready()
        self.assertEqual(call.call_args.args, ("GET", dfs.TASKS_READY_PATH))
        self.assertEqual(call.call_count, 1)
        self.assertEqual(result["task_ids"], [STANDARD_ID])
        self.assertEqual(result["cost_usd"], "0")
        self.assertNotIn("evil.example", json.dumps(result))
        document = standard_response(task_cost="0", results=None)
        document["tasks"][0]["result_count"] = 0
        with patch.object(self.client, "_request", return_value=document):
            self.assertEqual(self.client.pending_tasks_ready()["task_ids"], [])


class HttpTests(unittest.TestCase):
    def test_fixed_tls_host_basic_auth_one_request_and_size_bound(self):
        connection = MagicMock()
        connection.getresponse.return_value.status = 302
        connection.getresponse.return_value.read.return_value = b"redirect"
        connection.getresponse.return_value.getheader.return_value = "identity"
        credentials = dfs.Credentials("fixture-login", "fixture-password")
        with patch.object(dfs.http.client, "HTTPSConnection", return_value=connection) as constructor:
            status, _ = dfs._http_request(credentials, "GET", dfs.ACCOUNT_PATH, None, 4)
        self.assertEqual(status, 302)
        self.assertEqual(constructor.call_args.args, ("api.dataforseo.com",))
        self.assertTrue(constructor.call_args.kwargs["context"].check_hostname)
        self.assertEqual(constructor.call_args.kwargs["context"].verify_mode, dfs.ssl.CERT_REQUIRED)
        connection.request.assert_called_once()
        headers = connection.request.call_args.kwargs["headers"]
        encoded = base64.b64encode(b"fixture-login:fixture-password").decode()
        self.assertEqual(headers["Authorization"], "Basic " + encoded)
        connection.getresponse.return_value.read.assert_called_once_with(dfs.MAX_BYTES + 1)
        connection.close.assert_called_once()

    @unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Linux bounded adapter")
    def test_redirect_never_becomes_a_follow_up_request(self):
        client = dfs.DataForSEOClient(dfs.Credentials("fixture-login", "fixture-password"), timeout=1)
        with patch.object(dfs, "_http_request", return_value=(302, b"")):
            with self.assertRaises(dfs.ProviderError) as caught:
                client._request("POST", dfs.SEARCH_PATH, [])
        self.assertTrue(caught.exception.indeterminate)

    @unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Linux bounded adapter")
    def test_hard_deadline_and_exception_messages_do_not_leak_secrets(self):
        client = dfs.DataForSEOClient(dfs.Credentials("fixture-login", "fixture-password"), timeout=0.1)
        started = time.monotonic()
        with patch.object(dfs, "_http_request", side_effect=lambda *args: time.sleep(3)):
            with self.assertRaises(dfs.ProviderError) as caught:
                client._request("POST", dfs.SEARCH_PATH, [])
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(caught.exception.indeterminate)
        with patch.object(dfs, "_http_request", side_effect=OSError("fixture-password")):
            with self.assertRaises(dfs.ProviderError) as caught:
                client._request("POST", dfs.SEARCH_PATH, [])
        self.assertNotIn("fixture-password", str(caught.exception))

    @unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Linux bounded adapter")
    def test_large_body_is_drained_before_join_and_json_shape_validated(self):
        client = dfs.DataForSEOClient(dfs.Credentials("fixture-login", "fixture-password"), timeout=2)
        body = json.dumps({"padding": "a" * 200000}).encode()
        with patch.object(dfs, "_http_request", return_value=(200, body)):
            self.assertEqual(len(client._request("GET", dfs.ACCOUNT_PATH)["padding"]), 200000)
        with patch.object(dfs, "_http_request", return_value=(200, b"[1]")):
            with self.assertRaises(dfs.ProviderError):
                client._request("GET", dfs.ACCOUNT_PATH)


if __name__ == "__main__":
    unittest.main()
