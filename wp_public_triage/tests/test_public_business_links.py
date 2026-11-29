"""Cached listing pilot: proof integrity, no provider, bounded business import."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.business import business_configuration, business_report, run_business, is_standard_business_search
from wp_public_triage.business_review import review_business
from wp_public_triage.pipeline import record_page
from wp_public_triage.public_business_links import (
    VERSION, audit_public_business_links, create_public_business_links,
    public_business_links_report, run_public_business_links, validate_child,
    run_public_business_child,
)
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import html_page


A = "https://camping.example/"
B = "https://traiteur.example/"
C = "https://second-traiteur.example/"


class PublicBusinessLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network"))
        self.network.start()
        self.sleep = patch("wp_public_triage.storage.time.sleep")
        self.sleep.start()
        self.calls = []

    def tearDown(self):
        self.sleep.stop()
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def organization(self, url):
        with self.store.transaction():
            sid = self.store.site(url)
            self.store.db.execute("INSERT OR IGNORE INTO organizations(site_id,name,role) VALUES (?,'Business','business')", (sid,))
            org = self.store.one("SELECT id FROM organizations WHERE site_id=?", (sid,))["id"]
            self.store.db.execute("INSERT OR IGNORE INTO organization_roles VALUES (?,'business')", (org,))
        return sid, org

    def source(self, url=A, *, city="Quimper", activity="camping", html=None, page_extra=None, publisher="directory.example"):
        batch = self.store.create_batch(business_configuration(city, activity), source="business")
        source_url = "https://" + publisher + "/profile/" + batch
        _, org = self.organization(source_url)
        with self.store.transaction():
            tid = self.store.enqueue(batch, org, source_url, "client")
        text = html if html is not None else '<h1>Maison Exemple</h1><address>Coordonnées de la maison <a href="%s">Website</a></address>' % url
        page = html_page(source_url, text, fetched_at=now(), sha256=hashlib.sha256(text.encode()).hexdigest())
        page.update(page_extra or {})
        return record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (tid,)), page)

    def collector(self, pages, hook=None):
        def collect(url, *, seconds, max_requests, before_request):
            self.calls.append(url)
            self.assertLessEqual(seconds, 20)
            self.assertLessEqual(max_requests, 18)
            before_request(url)
            if hook: hook(url)
            return deepcopy(pages[url])
        return collect

    def home(self, url, links="", **extra):
        return html_page(url, '<title>Maison Exemple</title><meta name="generator" content="WordPress 6.7">'
                         '<h1>Maison Exemple</h1><p>Camping et traiteur.</p><address>12 rue Exemple, 29000 Quimper</address>' + links,
                         fetched_at=now(), **extra)

    def test_three_real_shapes_and_no_follow_exclusion(self):
        a = self.source()
        b = self.source(B, city="Albi", activity="traiteur", html='<main><section><header><h1>Restaurant Exemple</h1>'
                        '<address><div>Site internet <span><a href="%s" rel="noopener noreferrer">%s</a></span></div></address>'
                        '</header></section></main><footer><h1>Suivez-nous</h1></footer>' % (B, B))
        c = self.source(C, city="Albi", activity="traiteur", html='<h1>Traiteur Exemple</h1><div>Contactez-moi : '
                        '<a href="%s">Site web</a></div>' % C)
        before = self.store.api_totals()
        links = audit_public_business_links(self.store, [c, a, b])
        self.assertEqual({l["url"] for l in links}, {A, B, C})
        self.assertTrue(all(l["source_sha256"] and l["locator"] and l["source_observed_at"] for l in links))
        self.assertEqual(self.store.api_totals(), before)
        nofollow = self.source(html='<h1>Restaurant</h1><a rel="nofollow" href="%s">Visiter le site</a>' % B)
        with self.assertRaisesRegex(ValueError, "unique"):
            create_public_business_links(self.store, [nofollow])

    def test_paid_search_adoption_recognizes_only_two_existing_immutable_forms(self):
        plain=business_configuration("Albi","traiteur")
        suffixed={**plain,"business_query_policy":"own-site-suffix-1","queries":["traiteur Albi site officiel"]}
        for config in (plain,suffixed):
            before=deepcopy(config)
            self.assertTrue(is_standard_business_search(config))
            self.assertEqual(config,before)
        for changes in [
            {"queries":[] ,"direct_discovery_kind":VERSION},
            {"direct_discovery_kind":"public-error-search-1"},
            {"queries":["traiteur Albi site officiel"]},
            {"business_query_policy":"own-site-suffix-1"},
            {"business_query_policy":"unknown"}, {"search_mode":"live"},
            {"channel":"agency"}, {"activity":""}, {"city":None},
            {"queries":["another query"]}, {"append_city":False}, {"search_preset":"fixed"},
        ]:
            with self.subTest(changes=changes):
                self.assertFalse(is_standard_business_search({**plain,**changes}))
        self.assertFalse(is_standard_business_search(None))

    def test_cli_child_resume_does_not_load_credentials_or_create_provider(self):
        from wp_public_triage.cli import main
        parent = create_public_business_links(self.store, [self.source()])['id']
        report = public_business_links_report(self.store, parent)
        child = report['children'][0]['batch_id']
        before = self.store.api_totals()
        def finish(store, batch_id, **kwargs):
            self.assertEqual(batch_id, child)
            with store.transaction():
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch_id,))
            return store.summary(batch_id)
        with patch('wp_public_triage.cli.load_credentials', side_effect=AssertionError('Public import needs no credentials')), \
                patch('wp_public_triage.cli.DataForSEOClient', side_effect=AssertionError('No provider')), \
                patch('wp_public_triage.public_business_links.run_public_business_child', side_effect=finish) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            result = main(['--db', str(self.store.path), 'resume', child])
        self.assertEqual(result, 0)
        run.assert_called_once()
        self.assertEqual(self.store.api_totals(), before)

    def test_business_command_does_not_adopt_a_newer_public_import_child(self):
        from wp_public_triage.cli import main
        old = self.store.create_batch(business_configuration('Quimper', 'camping'), source='business')
        frozen = self.store.batch(old)['config']
        parent = create_public_business_links(self.store, [self.source()])['id']
        imported = public_business_links_report(self.store, parent)['children'][0]['batch_id']
        selected = []
        def finish(store, batch_id, **kwargs):
            selected.append(batch_id)
            with store.transaction():
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch_id,))
            return store.summary(batch_id)
        with patch('wp_public_triage.cli.load_credentials', return_value=object()), \
                patch('wp_public_triage.cli.DataForSEOClient', return_value=object()), \
                patch('wp_public_triage.business.run_business', side_effect=finish), \
                contextlib.redirect_stdout(io.StringIO()):
            result = main(['--db', str(self.store.path), 'business', '--city', 'Quimper', '--activity', 'camping'])
        # source() also creates a real Standard batch. Either normal batch is
        # admissible; the newer no-provider child must never be selected.
        self.assertEqual(result, 0)
        self.assertNotEqual(selected, [imported])
        self.assertTrue(is_standard_business_search(self.store.batch(selected[0])['config']))
        self.assertEqual(self.store.batch(old)['config'], frozen)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_expansion_adopts_standard_search_and_keeps_public_import_distinct(self):
        from wp_public_triage.corpus_expansion import create_plan, report, run_plan
        oid = self.source()
        standard = self.store.rows("SELECT id FROM batches WHERE source='business' ORDER BY rowid DESC")[0]['id']
        old = self.store.batch(standard)['config']
        parent = create_public_business_links(self.store, [oid])['id']
        imported = public_business_links_report(self.store, parent)['children'][0]['batch_id']
        plan = create_plan(self.store, [{'kind': 'business', 'city': 'Quimper', 'activity': 'camping'}])
        def finish(store, batch_id, **kwargs):
            self.assertEqual(batch_id, standard)
            with store.transaction():
                store.db.execute("UPDATE batches SET state='complete' WHERE id=?", (batch_id,))
        with patch('wp_public_triage.corpus_expansion.run_business', side_effect=finish):
            run_plan(self.store, plan, client=object(), progress=lambda _:None)
        self.assertEqual(report(self.store, plan)['steps'][0]['batch_id'], standard)
        self.assertNotEqual(standard, imported)
        self.assertEqual(self.store.batch(standard)['config'], old)
        self.assertEqual(self.store.api_totals()['calls'], 0)

    def test_source_guards_are_atomic_before_children_or_http(self):
        cases = [
            {"page_extra": {"sha256": "0" * 64}}, {"page_extra": {"truncated": True}},
            {"page_extra": {"status": 403, "error": "robots.txt interdit cette URL"}},
            {"page_extra": {"fetched_at": "2100-01-01T00:00:00+00:00"}},
            {"page_extra": {"requested_url": "https://wrong.example/"}},
            {"html": '<h1>Maison</h1><meta name="robots" content="index,nofollow"><a href="%s">Website</a>' % A},
            {"html": '<h1>Maison</h1><footer><a href="%s">Website</a></footer>' % A},
            {"html": '<h1>A</h1><h1>B</h1><a href="%s">Website</a>' % A},
            {"html": '<h1>A</h1><a href="%s">Website</a><a href="%s">Site web</a>' % (A, B)},
            {"html": '<h1>A</h1><a hidden href="%s">Website</a>' % A},
        ]
        for case in cases:
            with self.subTest(case=case):
                oid = self.source(**case)
                count = self.store.one("SELECT count(*) n FROM batches")["n"]
                with self.assertRaises(ValueError): create_public_business_links(self.store, [oid])
                self.assertEqual(self.store.one("SELECT count(*) n FROM batches")["n"], count)
        oid = self.source()
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET observed_at='2000-01-01T00:00:00+00:00' WHERE id=?", (oid,))
        with self.assertRaises(ValueError): create_public_business_links(self.store, [oid])
        oid = self.source()
        with self.store.transaction():
            self.store.db.execute("UPDATE observations SET raw_expires_at=? WHERE id=?", ((datetime.now(timezone.utc)-timedelta(days=1)).isoformat(), oid))
        with self.assertRaises(ValueError): create_public_business_links(self.store, [oid])
        self.assertEqual(self.store.rows("SELECT * FROM http_calls"), [])

    def test_create_only_idempotent_fixed_global_bounds_no_fictional_ledger(self):
        oids = [self.source(), self.source(B, city="Albi", activity="traiteur"), self.source(C, city="Albi", activity="traiteur")]
        manifest = create_public_business_links(self.store, oids)
        self.assertEqual(create_public_business_links(self.store, list(reversed(oids))), manifest)
        configs = [self.store.batch(c["batch_id"])["config"] for c in manifest["children"]]
        self.assertEqual(len(configs), 2)
        self.assertEqual(sum(c["max_gets"] for c in configs), 30)
        self.assertEqual(sum(c["max_seconds"] for c in configs), 120)
        self.assertTrue(all(c["queries"] == [] for c in configs))
        self.assertEqual(self.store.rows("SELECT * FROM api_calls"), [])
        self.assertEqual(self.store.rows("SELECT * FROM relations"), [])
        self.assertEqual(self.store.rows("SELECT * FROM business_targets"), [])
        self.assertEqual(self.store.rows("SELECT * FROM http_calls"), [])
        self.assertEqual({d["observed_at"] for d in manifest["discoveries"]}, {l["source_observed_at"] for l in manifest["links"]})

    def test_resume_reuses_children_evidence_observations_and_zero_api(self):
        oids = [self.source(), self.source(B)]
        manifest = create_public_business_links(self.store, oids)
        collector = self.collector({A:self.home(A), B:self.home(B)})
        first = run_public_business_links(self.store, manifest["id"], collector=collector, progress=lambda _:None, stop_after=1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(first["children"][0]["state"], "paused")
        second = run_public_business_links(self.store, manifest["id"], collector=collector, progress=lambda _:None)
        self.assertEqual(self.calls, [A, B])
        self.assertEqual(second["children"][0]["state"], "complete")
        self.assertEqual(second["http_gets"], 2)
        self.assertEqual(self.store.rows("SELECT * FROM api_calls"), [])
        self.assertEqual(self.store.rows("SELECT * FROM claims"), [])
        targets = second["children"][0]["business"]["targets"]
        self.assertEqual(len(targets), 2)
        self.assertTrue(all(t["automatic_eligible"] for t in targets))
        self.assertEqual({r["role"] for r in self.store.rows("SELECT role FROM organizations")}, {"business"})
        self.assertEqual(create_public_business_links(self.store, oids)["children"], manifest["children"])
        self.assertEqual(len(self.calls), 2)

    def old_review(self, url=A, *, city="Quimper", activity="camping", decision="rejected"):
        bid = self.store.create_batch(business_configuration(city, activity), source="business")
        sid, oid = self.organization(url)
        with self.store.transaction():
            cur = self.store.db.execute("INSERT INTO business_targets(batch_id,site_id,organization_id) VALUES (?,?,?)", (bid, sid, oid))
        return review_business(self.store, cur.lastrowid, decision, "Choix humain conservé")

    def test_rejected_context_before_seed_and_alias_is_preserved(self):
        review = self.old_review("https://www.camping.example/")
        with self.store.transaction():
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,301)",
                                 (self.store.one("SELECT id FROM sites WHERE identity_key='https://www.camping.example'")["id"], self.source(), "https://www.camping.example/", A))
        manifest = create_public_business_links(self.store, [self.source()])
        result = run_public_business_links(self.store, manifest["id"], collector=self.collector({}), progress=lambda _:None)
        self.assertEqual(self.calls, [])
        self.assertEqual(result["context_reviews"][0]["review"]["id"], review["id"])
        self.assertEqual(len(result["discoveries"]), 1)
        self.assertEqual(result["children"][0]["business"]["targets"], [])

    def test_rejection_other_activity_does_not_transfer(self):
        self.old_review(activity="restaurant")
        manifest = create_public_business_links(self.store, [self.source()])
        run_public_business_links(self.store, manifest["id"], collector=self.collector({A:self.home(A)}), progress=lambda _:None)
        self.assertEqual(self.calls, [A])

    def test_rejected_source_cannot_authorize_destination_but_other_provenance_can(self):
        a=self.source()
        self.old_review("https://directory.example/")
        manifest=create_public_business_links(self.store,[a])
        report=run_public_business_links(self.store,manifest["id"],collector=self.collector({}),progress=lambda _:None)
        self.assertEqual(self.calls,[])
        self.assertFalse(report["source_context_reviews"][0]["allows_destination_visit"])
        b=self.source(publisher="other-directory.example")
        combined=create_public_business_links(self.store,[a,b])
        result=run_public_business_links(self.store,combined["id"],collector=self.collector({A:self.home(A)}),progress=lambda _:None)
        self.assertEqual(self.calls,[A])
        target=result["children"][0]["business"]["targets"][0]
        self.assertEqual(len(target["discoveries"]),2)
        self.assertEqual(len(result["source_context_reviews"]),2)

    def test_source_rejection_between_visits_cancels_remaining_destination(self):
        manifest=create_public_business_links(self.store,[self.source(),self.source(B)])
        def reject_source(url):
            if url==A:self.old_review("https://directory.example/")
        report=run_public_business_links(self.store,manifest["id"],collector=self.collector({A:self.home(A)},reject_source),progress=lambda _:None)
        self.assertEqual(self.calls,[A])
        bid=manifest["children"][0]["batch_id"]
        task=self.store.one("SELECT state,error FROM tasks WHERE batch_id=? AND url=?",(bid,B))
        self.assertEqual(task["state"],"skipped")
        self.assertIn("sources",task["error"])
        self.assertEqual(len(report["discoveries"]),2)

    def test_rejection_after_task_selection_still_prevents_http_reservation(self):
        manifest=create_public_business_links(self.store,[self.source()])
        def reject_at_progress(_):self.old_review("https://directory.example/")
        def collector(url,*,seconds,max_requests,before_request):
            with self.assertRaisesRegex(ValueError,"revue humaine"):
                before_request(url)
            return html_page(url,"",fetched_at=now(),status=None,error="Visite exclue par revue humaine",requests=0)
        run_public_business_links(self.store,manifest["id"],collector=collector,progress=reject_at_progress)
        self.assertEqual(self.store.rows("SELECT * FROM http_calls"),[])

    def test_human_rejection_between_visits_cancels_only_pending(self):
        manifest = create_public_business_links(self.store, [self.source(), self.source(B)])
        def reject_second(url):
            if url == A: self.old_review(B)
        result = run_public_business_links(self.store, manifest["id"], collector=self.collector({A:self.home(A)}, reject_second), progress=lambda _:None)
        self.assertEqual(self.calls, [A])
        bid = manifest["children"][0]["batch_id"]
        task = self.store.one("SELECT state,error FROM tasks WHERE batch_id=? AND url=?", (bid, B))
        self.assertEqual(task["state"], "skipped")
        self.assertIn("humaine", task["error"])
        self.assertEqual(len(result["discoveries"]), 2)

    def test_deduplicate_proven_alias_and_keep_multiple_provenances(self):
        a = self.source(); b = self.source("https://www.camping.example/")
        sid, _ = self.organization(A)
        with self.store.transaction():
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,308)", (sid, a, "https://www.camping.example/", A))
        manifest = create_public_business_links(self.store, [a,b])
        result = run_public_business_links(self.store, manifest["id"], collector=self.collector({A:self.home(A)}), progress=lambda _:None)
        targets = result["children"][0]["business"]["targets"]
        self.assertEqual(self.calls, [A])
        self.assertEqual(len(targets), 1)
        self.assertEqual(len(targets[0]["discoveries"]), 2)
        self.assertEqual(len(manifest["links"]), 2)

    def test_import_cannot_bypass_existing_failed_api_or_modified_provenance(self):
        for mutation in ["ledger", "discovery", "config"]:
            with self.subTest(mutation=mutation):
                manifest = create_public_business_links(self.store, [self.source()])
                bid = manifest["children"][0]["batch_id"]
                with self.store.transaction():
                    if mutation == "ledger":
                        call,_ = self.store.reserve_api(bid, "search_submit", "old", "0.0006")
                        self.store.finish_api(call["id"], error="Indeterminate old POST", indeterminate=True)
                    elif mutation == "discovery":
                        self.store.db.execute("UPDATE discoveries SET data_json='{}' WHERE batch_id=?", (bid,))
                    else:
                        config=self.store.batch(bid)["config"];config["max_gets"]=100
                        self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?", (dumps(config),bid))
                with self.assertRaises(ValueError):
                    run_public_business_links(self.store, manifest["id"], collector=self.collector({}), progress=lambda _:None)
        self.assertEqual(self.calls, [])

    def test_refusal_is_observed_and_never_becomes_wordpress(self):
        manifest = create_public_business_links(self.store, [self.source()])
        refused = html_page(A, "", fetched_at=now(), status=None, error="robots.txt interdit cette URL")
        report = run_public_business_links(self.store, manifest["id"], collector=self.collector({A:refused}), progress=lambda _:None)
        bid=manifest["children"][0]["batch_id"]
        observation=self.store.one("SELECT o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (bid,))
        self.assertIn("robots.txt interdit", observation["page_json"])
        self.assertFalse(report["children"][0]["business"]["targets"][0]["qualified"])

    def test_internal_qualification_is_one_hop_and_honors_nofollow(self):
        manifest = create_public_business_links(self.store, [self.source()])
        contact = A+"contact/"; legal=A+"mentions-legales/"
        pages={A:self.home(A, '<a href="/contact/">Contact</a><a rel="nofollow" href="/mentions-legales/">Mentions légales</a>'),
               contact:self.home(contact, '<a href="/mentions-legales/">Mentions légales</a>')}
        run_public_business_links(self.store, manifest["id"], collector=self.collector(pages), progress=lambda _:None)
        self.assertEqual(self.calls, [A,contact])
        bid=manifest["children"][0]["batch_id"]
        self.assertEqual([r["depth"] for r in self.store.rows("SELECT depth FROM tasks WHERE batch_id=? ORDER BY id", (bid,))], [0,1])
        self.assertIsNone(self.store.one("SELECT id FROM tasks WHERE batch_id=? AND url=?", (bid,legal)))

    def test_no_replacement_quota_after_get_limit(self):
        manifest=create_public_business_links(self.store,[self.source()]);bid=manifest["children"][0]["batch_id"]
        # Exhaust the immutable quota in the fixture; resuming must not mint a child.
        _,org=self.organization(A)
        with self.store.transaction():
            task=self.store.enqueue(bid,org,A,"client")
            for i in range(30): self.store.db.execute("INSERT INTO http_calls(batch_id,task_id,url,reserved_at) VALUES (?,?,?,?)",(bid,task,A,now()))
        first=run_public_business_links(self.store,manifest["id"],collector=self.collector({}),progress=lambda _:None)
        second=run_public_business_links(self.store,manifest["id"],collector=self.collector({}),progress=lambda _:None)
        self.assertEqual(first["http_gets"],30);self.assertEqual(second["http_gets"],30)
        self.assertEqual(first["children"][0]["state"],"limited")
        self.assertEqual(self.calls,[])
        self.assertEqual(create_public_business_links(self.store,[manifest["source_observation_ids"][0]])["children"],manifest["children"])

    def test_readonly_historical_views_survive_expired_or_incoherent_source(self):
        from wp_public_triage.corpus import corpus_snapshot
        for invalid in ["expired", "sha"]:
            with self.subTest(invalid=invalid):
                oid=self.source(publisher=invalid+".example")
                manifest=create_public_business_links(self.store,[oid]);bid=manifest["children"][0]["batch_id"]
                run_public_business_links(self.store,manifest["id"],collector=self.collector({A:self.home(A)}),progress=lambda _:None)
                with self.store.transaction():
                    if invalid=="expired":
                        self.store.db.execute("UPDATE observations SET raw_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(oid,))
                    else:
                        page=json.loads(self.store.one("SELECT page_json FROM observations WHERE id=?",(oid,))["page_json"])
                        page["sha256"]="0"*64
                        self.store.db.execute("UPDATE observations SET page_json=? WHERE id=?",(dumps(page),oid))
                state=self.store.batch(bid)["state"];calls=len(self.calls)
                with Store(self.store.path,readonly=True) as reader:
                    report=business_report(reader,bid)
                    self.assertEqual(report["public_business_links"]["state"],"unknown")
                    self.assertFalse(report["public_business_links"]["network_eligible"])
                    self.assertEqual(len(report["targets"]),1)
                    self.assertTrue(corpus_snapshot(reader)["sites"])
                with self.assertRaises(ValueError):run_business(self.store,bid,collector=self.collector({}),progress=lambda _:None)
                self.assertEqual(self.store.batch(bid)["state"],state)
                self.assertEqual(len(self.calls),calls)

    def test_source_rejection_keeps_historical_target_and_read_status(self):
        oid=self.source();manifest=create_public_business_links(self.store,[oid]);bid=manifest["children"][0]["batch_id"]
        run_public_business_links(self.store,manifest["id"],collector=self.collector({A:self.home(A)}),progress=lambda _:None)
        self.old_review("https://directory.example/")
        with Store(self.store.path,readonly=True) as reader:
            report=business_report(reader,bid)
        self.assertEqual(report["public_business_links"]["state"],"excluded_by_human_review")
        self.assertFalse(report["public_business_links"]["network_eligible"])
        self.assertEqual(len(report["targets"]),1)
        self.assertEqual(len(report["targets"][0]["assessments"]),1)

    def test_selected_child_resume_does_not_run_other_context(self):
        manifest=create_public_business_links(self.store,[self.source(),self.source(B,city="Albi",activity="traiteur")])
        selected=next(c for c in manifest["children"] if c["city"]=="Quimper")
        result=run_public_business_child(self.store,selected["batch_id"],collector=self.collector({A:self.home(A)}),progress=lambda _:None)
        self.assertEqual(self.calls,[A])
        self.assertEqual(result["public_business_links"]["state"],"pending")
        self.assertEqual(len(result["public_business_links"]["children"]),2)
        finished=run_public_business_links(self.store,manifest["id"],collector=self.collector({B:self.home(B)}),progress=lambda _:None)
        self.assertEqual(finished["state"],"complete")
        self.assertEqual(self.calls,[A,B])

    def test_standalone_create_and_resume_require_lock_before_opening_store(self):
        from wp_public_triage.cli import runner_lock
        from wp_public_triage.public_business_links import main
        oid=self.source();manifest=create_public_business_links(self.store,[oid])
        for selection in [["--sources",str(oid),"--create-only"],["--resume",manifest["id"]]]:
            with self.subTest(selection=selection),runner_lock(self.store.path):
                with patch("wp_public_triage.public_business_links.Store") as opened:
                    with self.assertRaisesRegex(ValueError,"autre exécuteur"):
                        main(["--db",str(self.store.path),*selection])
                    opened.assert_not_called()

    def test_read_report_exposes_real_unexpected_api_ledger_and_blocks_network(self):
        manifest=create_public_business_links(self.store,[self.source()]);bid=manifest["children"][0]["batch_id"]
        call,_=self.store.reserve_api(bid,"search_submit","unexpected","0.0006")
        self.store.finish_api(call["id"],error="Old uncertain call",indeterminate=True)
        before=self.store.api_totals()
        with Store(self.store.path,readonly=True) as reader:
            report=public_business_links_report(reader,manifest["id"])
        self.assertEqual(report["api_calls"],1)
        self.assertEqual(report["children"][0]["business"]["public_business_links"]["state"],"unknown")
        with self.assertRaises(ValueError):run_public_business_links(self.store,manifest["id"],collector=self.collector({}),progress=lambda _:None)
        self.assertEqual(self.store.api_totals(),before)
        self.assertEqual(self.calls,[])

    def test_published_https_never_uses_older_http_identity_or_downward_alias(self):
        for direction in ["upgrade", "downgrade"]:
            with self.subTest(direction=direction):
                secure="https://"+direction+".example/";insecure="http://"+direction+".example/"
                sid,_=self.organization(insecure)
                oid=self.source(secure)
                a,b=(insecure,secure) if direction=="upgrade" else (secure,insecure)
                with self.store.transaction():
                    self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,301)",(sid,oid,a,b))
                manifest=create_public_business_links(self.store,[oid]);bid=manifest["children"][0]["batch_id"]
                item=json.loads(manifest["discoveries"][0]["data_json"])
                self.assertEqual(item["import_fetch_url"],secure)
                failed=html_page(secure,"",fetched_at=now(),status=None,error="TLS certificate verification failed",
                                 transport_diagnostic={"category":"tls_certificate_verification"})
                run_public_business_links(self.store,manifest["id"],collector=self.collector({secure:failed}),progress=lambda _:None)
                self.assertEqual(self.calls[-1],secure)
                self.assertNotIn(insecure,self.calls)
                self.assertEqual(self.store.rows("SELECT * FROM api_calls"),[])

    def test_proven_alias_refusal_keeps_original_url_date_and_prevents_new_get(self):
        insecure="http://camping.example/";sid,org=self.organization(insecure)
        oid=self.source()
        old=self.store.create_batch(business_configuration("Quimper","camping"),source="business")
        with self.store.transaction():
            tid=self.store.enqueue(old,org,insecure,"client")
        refused=html_page(insecure,"",fetched_at=now(),status=403,error="robots.txt interdit cette URL")
        observed=record_page(self.store,self.store.one("SELECT * FROM tasks WHERE id=?",(tid,)),refused)
        with self.store.transaction():
            self.store.db.execute("INSERT INTO aliases(site_id,observation_id,url,destination,status) VALUES (?,?,?,?,308)",(sid,oid,insecure,A))
        manifest=create_public_business_links(self.store,[oid]);bid=manifest["children"][0]["batch_id"]
        result=run_public_business_links(self.store,manifest["id"],collector=self.collector({}),progress=lambda _:None)
        self.assertEqual(self.calls,[])
        self.assertEqual(result["http_gets"],0)
        row=self.store.one("SELECT o.observed_at,o.page_json FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?",(bid,))
        page=json.loads(row["page_json"])
        self.assertEqual(row["observed_at"],refused["fetched_at"])
        self.assertEqual(page["reused_observation_id"],observed)
        self.assertEqual(page["requested_url"],insecure)
        self.assertEqual(page["alias_refusal_for_url"],A)
        self.assertFalse(result["children"][0]["business"]["targets"][0]["qualified"])

    def test_live_https_redirect_cannot_reserve_insecure_page_or_robots(self):
        manifest=create_public_business_links(self.store,[self.source()])
        def redirecting(url,*,seconds,max_requests,before_request):
            before_request(url)
            for insecure in ["http://camping.example/robots.txt","http://camping.example/"]:
                with self.assertRaisesRegex(ValueError,"HTTPS vers HTTP"):
                    before_request(insecure)
            return html_page(url,"",fetched_at=now(),status=None,error="Redirection HTTPS vers HTTP interdite")
        result=run_public_business_links(self.store,manifest["id"],collector=redirecting,progress=lambda _:None)
        self.assertEqual([r["url"] for r in self.store.rows("SELECT url FROM http_calls")],[A])
        self.assertEqual(result["api_calls"],0)


if __name__ == "__main__":
    unittest.main()
