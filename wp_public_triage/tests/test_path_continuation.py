"""A fresh continuation budget never fabricates observations or retries."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.path_continuation import NoPendingPaths, create_path_continuation, pending_path_count
from wp_public_triage.paths import _batch, create_path_check
from wp_public_triage.pipeline import record_page
from wp_public_triage.storage import Store, dumps, now
from wp_public_triage.tests.test_pipeline import html_page
from wp_public_triage.tests.test_refresh import additional_parent


URL = "https://continuation.example/"
OWNER = "a" * 32
LIMITS = {"max_gets": 300, "max_seconds": 600, "task_seconds": 20, "pages_per_site": 10}


class PathContinuationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "triage.sqlite3")
        self.addCleanup(self.store.close)
        guard = patch("socket.create_connection", side_effect=AssertionError("No live network"))
        guard.start(); self.addCleanup(guard.stop)
        _, self.site = additional_parent(self.store, URL)
        self.parent = create_path_check(self.store, "all", [self.site], pages_per_site=10)
        self.root = self.store.one("SELECT * FROM tasks WHERE batch_id=?", (self.parent,))
        self.observation = record_page(self.store, self.root,
            html_page(URL, '<h1>Entreprise fixture</h1>', fetched_at=now()))
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='limited',elapsed_seconds=601 WHERE id=?", (self.parent,))

    def task(self, path, *, state="pending", attempts=0, observation=False, site_id=None):
        with self.store.transaction():
            task = self.store.enqueue(self.parent, self.root["agency_id"], URL+path, "site_page", depth=1,
                priority=11, parent_task_id=self.root["id"], evidence={"kind":"published_internal_link",
                "site_id":self.site if site_id is None else site_id, "source_observation_id":self.observation,
                "source_url":URL,"source_observed_at":now(),"href_exact":"/"+path,"url":URL+path})
            self.store.db.execute("UPDATE tasks SET state=?,attempts=? WHERE id=?", (state, attempts, task))
        if observation:
            record_page(self.store, self.store.one("SELECT * FROM tasks WHERE id=?", (task,)),
                html_page(URL+path, "<h1>Déjà reçu</h1>", fetched_at=now()))
            with self.store.transaction():
                self.store.db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task))
        return task

    def continuation(self, parent=None, **options):
        return create_path_continuation(self.store, parent or self.parent,
            limits=options.pop("limits", LIMITS), owner_job_id=options.pop("owner_job_id", OWNER), **options)

    def test_only_unobserved_pending_or_interrupted_pages_receive_a_new_budget(self):
        pending = self.task("contact/", attempts=1)
        running = self.task("devis/", state="running", attempts=1)
        self.task("done/", state="done", observation=True)
        self.task("refused/", state="blocked")
        self.task("skipped/", state="skipped")
        self.task("already-received/", state="pending", observation=True)
        self.task("exhausted/", attempts=2)
        self.store.reserve_get(self.parent,pending,URL+"contact/")
        before = self.store.batch(self.parent), self.store.rows("SELECT * FROM tasks WHERE batch_id=?", (self.parent,)), self.store.api_totals()
        self.assertEqual(pending_path_count(self.store, self.parent), 2)
        child = self.continuation()
        batch = _batch(self.store, child)
        self.assertEqual(batch["elapsed_seconds"], 0)
        self.assertEqual((batch["config"]["max_gets"],batch["config"]["max_seconds"]),(200,600))
        self.assertEqual(batch["config"]["pages_per_site"], 10)
        tasks = self.store.rows("SELECT * FROM tasks WHERE batch_id=? ORDER BY id", (child,))
        self.assertEqual([task["url"] for task in tasks], [URL+"contact/",URL+"devis/"])
        self.assertEqual([task["attempts"] for task in tasks], [1,1])
        self.assertTrue(all(task["state"]=="pending" and task["depth"]==1 for task in tasks))
        self.assertEqual(before,(self.store.batch(self.parent),self.store.rows("SELECT * FROM tasks WHERE batch_id=?", (self.parent,)),self.store.api_totals()))
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?",(child,))["n"],0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?",(child,))["n"],0)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?",(self.parent,))["n"],1)

    def test_all_admissible_original_edges_and_discovery_ids_are_preserved_exactly(self):
        task = self.task("contact/")
        proof = {"kind":"published_internal_link","site_id":self.site,"source_observation_id":self.observation,"alternative":"second publication"}
        with self.store.transaction():
            discovery=self.store.add_discovery(self.parent,"fixture","original source",{"url":URL+"contact/"})
            self.store.enqueue(self.parent,self.root["agency_id"],URL+"contact/","site_page",depth=1,
                parent_task_id=self.root["id"],discovery_id=discovery,evidence=proof)
        original = self.store.rows("SELECT parent_task_id,discovery_id,evidence_json FROM task_edges WHERE task_id=? ORDER BY id",(task,))
        child = self.continuation()
        copied = self.store.rows("SELECT e.parent_task_id,e.discovery_id,e.evidence_json FROM task_edges e JOIN tasks t ON t.id=e.task_id WHERE t.batch_id=? ORDER BY e.id",(child,))
        self.assertEqual(original,copied)

    def test_repeated_request_reuses_the_same_child_even_with_new_requested_limits(self):
        self.task("contact/")
        child=self.continuation()
        self.assertEqual(self.continuation(limits={"max_seconds":1}),child)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],3)
        with self.assertRaises(ValueError):
            self.continuation(owner_job_id="b"*32)

    def test_limited_continuation_gets_another_explicit_child_with_complete_lineage(self):
        self.task("contact/", attempts=1)
        first=self.continuation()
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET state='limited',elapsed_seconds=601 WHERE id=?",(first,))
        second=self.continuation(first)
        self.assertNotEqual(first,second)
        config=self.store.batch(second)["config"]
        self.assertEqual(config["continuation_parent_batch_id"],first)
        self.assertEqual(config["continuation_batch_ids"],[self.parent,first])
        self.assertEqual(self.store.one("SELECT attempts FROM tasks WHERE batch_id=?",(second,))["attempts"],1)

    def test_human_exclusion_and_recent_refusal_receive_no_new_visit(self):
        self.task("contact/")
        config=self.store.batch(self.parent)["config"]
        config["excluded_path_site_ids"]=[self.site]
        with self.store.transaction():
            self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?",(dumps(config),self.parent))
        self.assertEqual(pending_path_count(self.store,self.parent),0)
        with self.assertRaises(NoPendingPaths):self.continuation()

    def test_recent_refusal_from_another_batch_does_not_get_a_replacement_attempt(self):
        self.task("contact/")
        other=create_path_check(self.store,"all",[self.site],pages_per_site=10)
        task=self.store.enqueue(other,self.root["agency_id"],URL+"contact/","site_page",evidence={"site_id":self.site})
        record_page(self.store,self.store.one("SELECT * FROM tasks WHERE id=?",(task,)),
            html_page(URL+"contact/","Forbidden",status=403,fetched_at=now()))
        self.assertEqual(pending_path_count(self.store,self.parent),0)

    def test_lowered_page_ceiling_does_not_replace_previously_committed_slots(self):
        self.task("first/",state="blocked")
        self.task("second/")
        self.task("third/")
        limits={**LIMITS,"pages_per_site":3,"max_seconds":30,"max_gets":20}
        self.assertEqual(pending_path_count(self.store,self.parent),2)
        self.assertEqual(pending_path_count(self.store,self.parent,limits=limits),1)
        child=self.continuation(limits=limits)
        self.assertEqual([t["url"] for t in self.store.rows("SELECT url FROM tasks WHERE batch_id=?",(child,))],[URL+"second/"])
        self.assertEqual(self.store.batch(child)["config"]["pages_per_site"],3)

    def test_current_page_ceiling_can_leave_no_admissible_destination_without_mutation(self):
        self.task("contact/",attempts=1)
        self.task("devis/")
        limits={**LIMITS,"pages_per_site":1}
        before=self.store.batch(self.parent),self.store.rows("SELECT * FROM tasks ORDER BY id"),self.store.rows("SELECT * FROM metadata ORDER BY key")
        self.assertEqual(pending_path_count(self.store,self.parent),2)
        self.assertEqual(pending_path_count(self.store,self.parent,limits=limits),0)
        self.assertEqual(before,(self.store.batch(self.parent),self.store.rows("SELECT * FROM tasks ORDER BY id"),self.store.rows("SELECT * FROM metadata ORDER BY key")))
        with self.assertRaises(NoPendingPaths):self.continuation(limits=limits)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],2)

    def test_current_page_ceiling_cannot_widen_the_parents_saved_selection(self):
        for index in range(11):self.task(f"page-{index}/")
        limits={**LIMITS,"pages_per_site":20}
        self.assertEqual(pending_path_count(self.store,self.parent),9)
        self.assertEqual(pending_path_count(self.store,self.parent,limits=limits),9)
        child=self.continuation(limits=limits)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM tasks WHERE batch_id=?",(child,))["n"],9)
        self.assertEqual(self.store.batch(child)["config"]["pages_per_site"],10)

    def test_count_rejects_invalid_current_limits_before_creating_work(self):
        self.task("contact/")
        for limits in ({"pages_per_site":0},{"pages_per_site":True},{"unknown":1},[]):
            with self.subTest(limits=limits),self.assertRaises(ValueError):
                pending_path_count(self.store,self.parent,limits=limits)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],2)

    def test_incomplete_or_cyclic_lineage_is_rejected_without_a_new_batch(self):
        self.task("contact/")
        config=self.store.batch(self.parent)["config"]
        config["continuation_parent_batch_id"]=self.parent
        with self.store.transaction():self.store.db.execute("UPDATE batches SET config_json=? WHERE id=?",(dumps(config),self.parent))
        before=self.store.one("SELECT COUNT(*) n FROM batches")["n"]
        with self.assertRaises(ValueError):self.continuation()
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],before)

    def test_invalid_budget_or_owner_never_creates_work(self):
        self.task("contact/")
        for changes in ({"owner_job_id":"invalid"},{"limits":None},{"limits":{"max_seconds":True}}, {"limits":{"max_gets":0}},{"limits":{"unknown":1}}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.continuation(**changes)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],2)

    def test_creation_failure_is_atomic_and_retry_cannot_leave_two_children(self):
        self.task("contact/")
        with patch.object(self.store,"enqueue",side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):self.continuation()
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM batches")["n"],2)
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM metadata WHERE key LIKE 'path_continuation:%'")["n"],0)
        child=self.continuation()
        self.assertEqual(self.continuation(),child)

    def test_an_unobserved_root_retains_its_scope_and_can_continue_published_links(self):
        parent=create_path_check(self.store,"all",[self.site],pages_per_site=5)
        root=self.store.one("SELECT * FROM tasks WHERE batch_id=?",(parent,))
        child=self.continuation(parent)
        copied=self.store.one("SELECT * FROM tasks WHERE batch_id=?",(child,))
        self.assertEqual((copied["url"],copied["depth"]),(URL,0))
        self.assertEqual(self.store.batch(child)["config"]["refresh_selections"],self.store.batch(parent)["config"]["refresh_selections"])
        self.assertEqual(self.store.rows("SELECT evidence_json,parent_task_id FROM task_edges WHERE task_id=?",(copied["id"],)),
                         self.store.rows("SELECT evidence_json,parent_task_id FROM task_edges WHERE task_id=?",(root["id"],)))


if __name__ == "__main__":
    unittest.main()
