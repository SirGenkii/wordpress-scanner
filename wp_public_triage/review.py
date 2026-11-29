"""Listes partagées et notes de revue, distinctes des observations automatiques.

Une liste référence des identités existantes ; elle ne copie pas les sites et ne
qualifie pas leurs relations. Les textes restent des données inertes à échapper
lors de leur affichage. Ce module ne collecte aucune page et ne crée aucune revue
de relation implicitement.
"""
from __future__ import annotations

from .storage import now


MAX_LIST_NAME = 100
MAX_NOTE_BODY = 4000
MAX_ACTOR_NAME = 100
MAX_IDENTIFIER = 2 ** 63 - 1


def _identifier(value, label):
    if type(value) is not int or not 1 <= value <= MAX_IDENTIFIER:
        raise ValueError(f"Identifiant de {label} invalide")
    return value


def _text(value, label, maximum, *, multiline=False):
    if not isinstance(value, str):
        raise ValueError(f"{label} doit être un texte")
    value = value.strip()
    allowed_controls = {"\n", "\r", "\t"} if multiline else set()
    if not value or len(value) > maximum:
        raise ValueError(f"{label} doit contenir entre 1 et {maximum} caractères")
    if any((ord(char) < 32 or ord(char) == 127) and char not in allowed_controls for char in value):
        raise ValueError(f"{label} contient un caractère de contrôle interdit")
    return value


def _site(store, site_id):
    site_id = _identifier(site_id, "site")
    site = store.one("SELECT id,identity_key AS site,first_seen FROM sites WHERE id=?", (site_id,))
    if site is None:
        raise ValueError("Site inconnu")
    return site


def _list(store, list_id):
    list_id = _identifier(list_id, "liste")
    selected = store.one("""
        SELECT l.*,COUNT(m.site_id) AS site_count FROM site_lists l
        LEFT JOIN site_list_members m ON m.list_id=l.id WHERE l.id=? GROUP BY l.id
    """, (list_id,))
    if selected is None:
        raise ValueError("Liste inconnue")
    return selected


def create_list(store, name):
    """Créer une liste, ou réutiliser celle du même nom exact après trim."""
    name = _text(name, "Le nom de liste", MAX_LIST_NAME)
    with store.transaction():
        store.db.execute("INSERT OR IGNORE INTO site_lists(name,created_at) VALUES (?,?)", (name, now()))
        list_id = store.one("SELECT id FROM site_lists WHERE name=?", (name,))["id"]
        return _list(store, list_id)


def lists(store):
    """Lire les listes et leurs nombres de sites sans créer de données."""
    return store.rows("""
        SELECT l.*,COUNT(m.site_id) AS site_count FROM site_lists l
        LEFT JOIN site_list_members m ON m.list_id=l.id
        GROUP BY l.id ORDER BY l.name COLLATE NOCASE,l.id
    """)


def add_to_list(store, list_id, site_id):
    """Ajouter une identité existante sans toucher aux autres listes ou revues."""
    with store.transaction():
        _list(store, list_id)
        _site(store, site_id)
        store.db.execute("INSERT OR IGNORE INTO site_list_members(list_id,site_id,added_at) VALUES (?,?,?)",
                         (list_id, site_id, now()))
        return store.one("SELECT * FROM site_list_members WHERE list_id=? AND site_id=?", (list_id, site_id))


def remove_from_list(store, list_id, site_id):
    """Retirer seulement l'appartenance demandée ; le site et ses preuves subsistent."""
    with store.transaction():
        _list(store, list_id)
        _site(store, site_id)
        result = store.db.execute("DELETE FROM site_list_members WHERE list_id=? AND site_id=?", (list_id, site_id))
        return {"list_id": list_id, "site_id": site_id, "removed": bool(result.rowcount)}


def add_note(store, site_id, body, actor="owner"):
    """Ajouter une note datée ; une remarque ne décide pas d'une relation commerciale."""
    body = _text(body, "La note", MAX_NOTE_BODY, multiline=True)
    actor = _text(actor, "L'auteur", MAX_ACTOR_NAME)
    with store.transaction():
        _site(store, site_id)
        result = store.db.execute("INSERT INTO site_notes(site_id,body,actor,created_at) VALUES (?,?,?,?)",
                                  (site_id, body, actor, now()))
        return store.one("SELECT * FROM site_notes WHERE id=?", (result.lastrowid,))


def add_note_once(store, site_id, body, actor="owner"):
    """Make repeated evidence reviews idempotent without turning them into decisions."""
    body = _text(body, "La note", MAX_NOTE_BODY, multiline=True)
    actor = _text(actor, "L'auteur", MAX_ACTOR_NAME)
    with store.transaction():
        _site(store, site_id)
        previous = store.one("SELECT * FROM site_notes WHERE site_id=? AND body=? AND actor=? ORDER BY id LIMIT 1", (site_id, body, actor))
        return previous or add_note(store, site_id, body, actor)


def site_review_data(store, site_id):
    """Lire le suivi du site partagé et chaque relation d'agence séparément.

    Les décisions sont lues dans l'historique existant de ``Store.review`` ; aucune
    synthèse de liste ou d'analyse technique ne remplace une décision humaine.
    """
    site = _site(store, site_id)
    selected_lists = store.rows("""
        SELECT l.*,m.added_at FROM site_lists l JOIN site_list_members m ON m.list_id=l.id
        WHERE m.site_id=? ORDER BY l.name COLLATE NOCASE,l.id
    """, (site_id,))
    notes = store.rows("SELECT * FROM site_notes WHERE site_id=? ORDER BY id DESC", (site_id,))
    relations = store.rows("""
        SELECT r.id,r.agency_id,r.site_id,o.name AS agency_name,s.identity_key AS agency_site
        FROM relations r JOIN organizations o ON o.id=r.agency_id JOIN sites s ON s.id=o.site_id
        WHERE r.site_id=? ORDER BY o.name COLLATE NOCASE,r.id
    """, (site_id,))
    for relation in relations:
        history = store.rows("SELECT * FROM reviews WHERE relation_id=? ORDER BY id", (relation["id"],))
        relation["reviews"] = history
        relation["review"] = history[-1] if history else None
    return {"site_id": site["id"], "site": site["site"], "first_seen": site["first_seen"],
            "lists": selected_lists, "notes": notes, "relations": relations}
