"""Revue d'identification directe, séparée des relations publiées par les agences."""
from .review import _identifier, _text
from .storage import now


def _target(store, target_id):
    _identifier(target_id, "candidat entreprise")
    target = store.one("SELECT * FROM business_targets WHERE id=?", (target_id,))
    if target is None:
        raise ValueError("Candidat entreprise inconnu")
    return target


def review_business(store, target_id, decision, reason, actor="owner"):
    if not isinstance(decision, str) or decision not in {"accepted", "rejected", "ambiguous"}:
        raise ValueError("Décision entreprise invalide")
    reason = _text(reason, "Le motif", 4000, multiline=True)
    actor = _text(actor, "L'auteur", 100)
    with store.transaction():
        _target(store, target_id)
        cursor = store.db.execute("INSERT INTO business_reviews(target_id,decision,reason,actor,reviewed_at) VALUES (?,?,?,?,?)",
                                  (target_id, decision, reason, actor, now()))
        return store.one("SELECT * FROM business_reviews WHERE id=?", (cursor.lastrowid,))


def business_review_history(store, target_id):
    """Même site, ville et activité : les choix survivent à un nouveau lot.

    Une décision pour une autre activité ou une autre zone n'est pas transférée.
    Le contexte et le lot d'origine restent attachés à chaque décision.
    """
    target = _target(store, target_id)
    return store.rows("""SELECT v.*,t.batch_id FROM business_reviews v
                         JOIN business_targets t ON t.id=v.target_id JOIN batches b ON b.id=t.batch_id
                         JOIN batches current ON current.id=? WHERE t.site_id=?
                         AND lower(b.city)=lower(current.city)
                         AND lower(json_extract(b.config_json,'$.activity'))=lower(json_extract(current.config_json,'$.activity'))
                         ORDER BY v.id""", (target["batch_id"], target["site_id"]))


def business_site_anchors(store, report):
    result = []
    for target in report["targets"]:
        history = business_review_history(store, target["target_id"])
        target = {**target, "reviews": history, "review": history[-1] if history else None}
        sources = {row["url"] for row in target.get("discoveries", [])}
        for assessment in target.get("assessments", []):
            if assessment.get("source_url"):
                sources.add(assessment["source_url"])
            data = assessment.get("result", {})
            for key in ("identity_evidence", "activity_evidence", "address_evidence", "other_address_evidence", "service_area_evidence"):
                sources.update(e["source_url"] for e in data.get(key, []) if e.get("source_url"))
        result.append({"site_id": target["site_id"], "site": target["site"], "business": target,
                       "reviews": [history[-1]] if history else [], "sources": sorted(sources)})
    return result
