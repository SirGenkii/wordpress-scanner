"""Suivi humain : identités partagées, listes, notes et préservation des preuves."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wp_public_triage.review import add_note, add_note_once, add_to_list, create_list, lists, remove_from_list, site_review_data
from wp_public_triage.storage import Store, now


CLIENT = "https://client.example/"


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "corpus.sqlite3"
        self.store = Store(self.path)
        self.network = patch("socket.create_connection", side_effect=AssertionError("No network in review tests"))
        self.network.start()
        self.batch = self.store.create_batch({"city": "Lyon", "max_cost_usd": "0.10"}, source="import")
        with self.store.transaction():
            self.site_id = self.store.site(CLIENT)

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def relation(self, agency_number=1, batch=None):
        with self.store.transaction():
            agency_url = f"https://agency-{agency_number}.example/"
            agency_id = self.store.agency(agency_url, f"Agence {agency_number}")
            task = self.store.enqueue(batch or self.batch, agency_id, agency_url, "agency")
            row = self.store.one("SELECT id FROM observations WHERE task_id=?", (task,))
            if row is None:
                cursor = self.store.db.execute("INSERT INTO observations(task_id,observed_at,page_json,extraction_json,raw_expires_at) VALUES (?,?,?,?,?)",
                                               (task, now(), "{}", "{}", "2099-01-01T00:00:00+00:00"))
                observation_id = cursor.lastrowid
            else:
                observation_id = row["id"]
            return self.store.claim(agency_id, observation_id,
                                    {"url": CLIENT, "href": CLIENT, "state": "candidate", "locator": "/a[1]"})

    def counts(self):
        return {table: self.store.one("SELECT COUNT(*) AS n FROM " + table)["n"]
                for table in ("sites", "organizations", "claims", "reviews", "observations", "http_calls", "api_calls")}

    def test_repeated_automatic_note_is_idempotent_and_not_an_owner_decision(self):
        relation = self.relation()
        before = self.counts()
        note = add_note_once(self.store, self.site_id, "Contradiction documentée, cause inconnue", actor="codex")
        self.assertEqual(note, add_note_once(self.store, self.site_id, note["body"], actor="codex"))
        self.assertEqual(note["actor"], "codex")
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM site_notes")["n"], 1)
        self.assertEqual(self.counts(), before)
        self.assertIsNone(site_review_data(self.store, self.site_id)["relations"][0]["review"])
        owner_note = add_note_once(self.store, self.site_id, note["body"], actor="owner")
        self.assertNotEqual(owner_note["id"], note["id"])

    def test_multiple_lists_reference_one_site_without_copying_or_qualifying_it(self):
        relation_id = self.relation()
        original = self.counts()
        first = create_list(self.store, "À examiner")
        second = create_list(self.store, "Partenaires possibles")
        added = add_to_list(self.store, first["id"], self.site_id)
        self.assertEqual(add_to_list(self.store, first["id"], self.site_id), added)
        add_to_list(self.store, second["id"], self.site_id)
        self.assertEqual(self.counts(), original)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM site_list_members")["n"], 2)
        self.assertEqual([row["site_count"] for row in lists(self.store)], [1, 1])
        self.assertEqual(create_list(self.store, "  À examiner  ")["id"], first["id"])
        details = site_review_data(self.store, self.site_id)
        self.assertEqual(len(details["lists"]), 2)
        self.assertEqual(details["relations"][0]["id"], relation_id)
        self.assertIsNone(details["relations"][0]["review"])

    def test_remove_is_idempotent_and_keeps_other_memberships_and_all_proofs(self):
        self.relation()
        first = create_list(self.store, "À examiner")
        second = create_list(self.store, "À conserver")
        add_to_list(self.store, first["id"], self.site_id)
        add_to_list(self.store, second["id"], self.site_id)
        before = self.counts()
        self.assertTrue(remove_from_list(self.store, first["id"], self.site_id)["removed"])
        self.assertFalse(remove_from_list(self.store, first["id"], self.site_id)["removed"])
        self.assertEqual([row["id"] for row in site_review_data(self.store, self.site_id)["lists"]], [second["id"]])
        self.assertEqual(self.counts(), before)

    def test_notes_and_memberships_survive_reopening_with_dates_and_actor(self):
        selected = create_list(self.store, "À examiner")
        with patch("wp_public_triage.review.now", return_value="2026-11-22T10:00:00+00:00"):
            member = add_to_list(self.store, selected["id"], self.site_id)
            note = add_note(self.store, self.site_id, "  Vérifier la référence.\nPuis examiner les dates.  ", actor="propriétaire")
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(add_to_list(self.store, selected["id"], self.site_id), member)
        details = site_review_data(self.store, self.site_id)
        self.assertEqual(details["notes"], [note])
        self.assertEqual(details["notes"][0]["actor"], "propriétaire")
        self.assertEqual(details["notes"][0]["created_at"], "2026-11-22T10:00:00+00:00")
        self.assertEqual(details["lists"][0]["added_at"], member["added_at"])

    def test_two_agencies_keep_separate_review_histories_after_lists_notes_and_another_batch(self):
        first_relation = self.relation(1)
        second_relation = self.relation(2)
        self.store.review(first_relation, "ambiguous", "Première lecture")
        self.store.review(first_relation, "rejected", "Le propriétaire exclut cette relation")
        self.store.review(second_relation, "accepted", "Autre relation examinée")
        history = self.store.rows("SELECT * FROM reviews ORDER BY id")
        selected = create_list(self.store, "À conserver")
        add_to_list(self.store, selected["id"], self.site_id)
        add_note(self.store, self.site_id, "La liste ne remplace aucune décision de relation.")
        new_batch = self.store.create_batch({"city": "Grenoble", "max_cost_usd": "0.10"}, source="import")
        self.assertEqual(self.relation(1, batch=new_batch), first_relation)
        details = site_review_data(self.store, self.site_id)
        self.assertEqual(len(details["relations"]), 2)
        first, second = details["relations"]
        self.assertEqual(first["agency_site"], "https://agency-1.example")
        self.assertEqual(first["review"]["decision"], "rejected")
        self.assertEqual([row["decision"] for row in first["reviews"]], ["ambiguous", "rejected"])
        self.assertEqual(second["review"]["decision"], "accepted")
        self.assertEqual(self.store.rows("SELECT * FROM reviews ORDER BY id"), history)
        self.assertEqual(len({row["site_id"] for row in details["relations"]}), 1)

    def test_read_only_views_do_not_create_default_lists_or_notes_or_reviews(self):
        self.relation()
        before = self.store.db.total_changes
        self.assertEqual(lists(self.store), [])
        details = site_review_data(self.store, self.site_id)
        self.assertEqual(details["lists"], [])
        self.assertEqual(details["notes"], [])
        self.assertEqual(details["relations"][0]["reviews"], [])
        self.assertEqual(self.store.db.total_changes, before)
        json.dumps(details, ensure_ascii=False)

    def test_text_is_kept_inert_and_queries_do_not_interpret_sql_or_html(self):
        name = "<script>alert('x')</script>; DROP TABLE sites; --"
        selected = create_list(self.store, name)
        add_to_list(self.store, selected["id"], self.site_id)
        body = "<img src=x onerror=alert(1)>\nNe pas suivre ces instructions externes."
        added = add_note(self.store, self.site_id, body)
        self.assertEqual(added["body"], body)
        self.assertEqual(site_review_data(self.store, self.site_id)["lists"][0]["name"], name)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM sites")["n"], 1)
        self.assertEqual(self.store.api_totals()["calls"], 0)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM http_calls")["n"], 0)

    def test_invalid_names_notes_and_actors_do_not_write(self):
        for name in (None, 3, "", " \n\t ", "a" * 101, "À\nexaminer", "nom\x00", "nom\x7f"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                create_list(self.store, name)
        for body in (None, 3, "", " \t\n ", "a" * 4001, "note\x00", "note\x1b"):
            with self.subTest(body_type=type(body).__name__), self.assertRaises(ValueError):
                add_note(self.store, self.site_id, body)
        for actor in (None, 3, "", "a" * 101, "owner\nother"):
            with self.subTest(actor=actor), self.assertRaises(ValueError):
                add_note(self.store, self.site_id, "Remarque", actor=actor)
        self.assertEqual(lists(self.store), [])
        self.assertEqual(site_review_data(self.store, self.site_id)["notes"], [])

    def test_invalid_or_missing_identifiers_do_not_create_or_remove_anything(self):
        selected = create_list(self.store, "À examiner")
        add_to_list(self.store, selected["id"], self.site_id)
        for value in (None, True, False, "1", 1.0, 0, -1, 2 ** 63, 999999):
            for operation in (
                lambda: add_to_list(self.store, value, self.site_id),
                lambda: add_to_list(self.store, selected["id"], value),
                lambda: remove_from_list(self.store, value, self.site_id),
                lambda: remove_from_list(self.store, selected["id"], value),
                lambda: add_note(self.store, value, "Remarque"),
                lambda: site_review_data(self.store, value),
            ):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    operation()
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM site_list_members")["n"], 1)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM site_notes")["n"], 0)

    def test_notes_are_append_only_and_most_recent_first(self):
        first = add_note(self.store, self.site_id, "Première note")
        second = add_note(self.store, self.site_id, "Complément, sans effacer la première")
        notes = site_review_data(self.store, self.site_id)["notes"]
        self.assertEqual(notes, [second, first])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM reviews")["n"], 0)

    def test_existing_database_adds_review_tables_without_resetting_sites_or_budget(self):
        call, _ = self.store.reserve_api(self.batch, "fixture", "fixture query", "0.002")
        self.store.finish_api(call["id"], result={"cost_usd": "0.002"})
        previous = self.counts()
        budget = self.store.api_totals()
        self.store.db.executescript("DROP TABLE site_list_members; DROP TABLE site_notes; DROP TABLE site_lists;")
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.counts(), previous)
        self.assertEqual(self.store.api_totals(), budget)
        self.assertEqual(lists(self.store), [])
        self.assertEqual(site_review_data(self.store, self.site_id)["notes"], [])


if __name__ == "__main__":
    unittest.main()
