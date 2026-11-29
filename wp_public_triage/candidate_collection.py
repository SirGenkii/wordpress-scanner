"""Collecte bornée de références candidates encore sans observation cliente.

Les CSV sont des vues, jamais une autorité de sélection. Le manifeste conserve
les vraies claims et leurs sources avant de créer les enfants sans recherche API.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from .anomaly_campaign import _groups
from .collection import collect_page, normalize_url
from .front import analyze_front_batch
from .pipeline import DEFAULTS, run_batch
from .qualification import qualify_batch
from .storage import Store, dumps, fingerprint, now, site_key
from .technology import analyze_observation


POLICY = "candidate-collection-1"
MAX_SITES = 500
CHILD_SIZE = 10
LIMITS = {"max_gets": 200, "max_seconds": 600, "task_seconds": 20,
          "cache_max_age_hours": 48}
FINISHED = {"complete", "limited"}


def _key(plan_id):
    if (not isinstance(plan_id, str) or len(plan_id) != 12
            or any(c not in "0123456789abcdef" for c in plan_id)):
        raise ValueError("Identifiant de collecte invalide")
    return "candidate_collection:" + plan_id


def _date(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def _save(store, plan):
    plan["updated_at"] = now()
    store.db.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (_key(plan["id"]), dumps(plan)))


def _load(store, plan_id):
    row = store.one("SELECT value FROM metadata WHERE key=?", (_key(plan_id),))
    if not row:
        raise ValueError("Collecte inconnue")
    return json.loads(row["value"])


def _ids(site_ids, limit):
    if type(limit) is not int or not 1 <= limit <= MAX_SITES:
        raise ValueError("Sélection de 1 à 500 sites requise")
    if site_ids is None:
        return None
    if (not isinstance(site_ids, (list, tuple)) or not site_ids
            or any(type(sid) is not int or sid < 1 for sid in site_ids)):
        raise ValueError("Liste non vide d'identifiants de sites requise")
    selected = sorted(set(site_ids))
    if len(selected) > limit:
        raise ValueError("La sélection dépasse sa limite")
    return selected


def _context(store, *, own_plan=None):
    sites = store.rows("SELECT id site_id,identity_key site FROM sites ORDER BY id")
    groups = _groups(store, sites)
    by_key = {row["site"]: row["site_id"] for row in sites}
    excluded = set()
    for row in store.rows("""SELECT r.site_id FROM relations r JOIN reviews v
        ON v.id=(SELECT MAX(id) FROM reviews WHERE relation_id=r.id)
        WHERE v.decision='rejected' AND r.site_id IS NOT NULL"""):
        excluded.add(groups[row["site_id"]])
    observed = set()
    for row in store.rows("""SELECT t.url,json_extract(o.page_json,'$.requested_url') requested_url,
        json_extract(o.page_json,'$.final_url') final_url FROM tasks t
        JOIN observations o ON o.task_id=t.id WHERE t.kind IN ('client','site_page')"""):
        for url in (row["url"], row["requested_url"], row["final_url"]):
            try:
                sid = by_key.get(site_key(url))
            except (ValueError, TypeError, UnicodeError):
                continue
            if sid is not None:
                observed.add(groups[sid])
    committed = set()
    for row in store.rows("SELECT value FROM metadata WHERE key LIKE 'candidate_collection:%'"):
        plan = json.loads(row["value"])
        if plan["id"] != own_plan:
            committed.update(groups[sid] for sid in plan["site_ids"] if sid in groups)
    return {"groups": groups, "sites": {row["site_id"]: row["site"] for row in sites},
            "excluded": excluded, "observed": observed, "committed": committed}


def _claim_rows(store):
    return store.rows("""SELECT c.id claim_id,c.relation_id,c.observation_id,c.data_json,
        r.site_id,r.agency_id,t.id parent_task_id,t.batch_id source_batch_id,t.kind,t.state source_task_state,
        t.agency_id source_agency_id,o.observed_at,o.raw_expires_at,
        COALESCE((SELECT state FROM claim_assessments WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),'active') assessment
        FROM claims c JOIN relations r ON r.id=c.relation_id
        JOIN observations o ON o.id=c.observation_id JOIN tasks t ON t.id=o.task_id
        WHERE r.site_id IS NOT NULL ORDER BY c.id DESC""")


def _proof(store, row, context, clock, sources):
    """Validate one frozen claim against its original, still retained response."""
    data = json.loads(row["data_json"])
    if (row["assessment"] != "active" or data.get("state") != "candidate"
            or data.get("partial_source") is not False or not data.get("url")
            or row["kind"] not in {"agency", "portfolio", "project", "qualification"}
            or row["source_task_state"] != "done"
            or row["agency_id"] != row["source_agency_id"]):
        return None
    try:
        url = normalize_url(data.get("fetch_url") or data["url"])
        if (normalize_url(data["url"]) != url
                or site_key(url) != context["sites"].get(row["site_id"])):
            return None
    except (ValueError, UnicodeError):
        return None
    observed = _date(row["observed_at"])
    expires = _date(row["raw_expires_at"])
    if observed is None or observed > clock or expires is None or expires <= clock:
        return None
    oid = row["observation_id"]
    if oid not in sources:
        raw = store.one("SELECT page_json FROM observations WHERE id=?", (oid,))
        page = json.loads(raw["page_json"])
        text, digest = page.get("text"), page.get("sha256")
        charset = re.search(r"charset\s*=\s*[\"']?([\w-]+)", page.get("content_type") or "", re.I)
        encoding = charset.group(1) if charset else "utf-8"
        try:
            try:
                body = text.encode(encoding) if isinstance(text, str) else None
            except LookupError:
                body = text.encode("utf-8")
        except UnicodeError:
            body = None
        valid = (isinstance(text, str) and isinstance(digest, str) and len(digest) == 64
                 and body is not None and hashlib.sha256(body).hexdigest() == digest
                 and page.get("fetched_at") == row["observed_at"]
                 and analyze_observation(page)["public_state"]["state"] == "observable")
        sources[oid] = page if valid else None
    page = sources[oid]
    if (page is None or data.get("source_observed_at") != row["observed_at"]
            or data.get("source_url") != page.get("final_url")):
        return None
    return {"site_id": row["site_id"], "canonical_site_id": context["groups"][row["site_id"]],
            "site": context["sites"][row["site_id"]], "url": url, "url_exact": data["url"],
            "claim_id": row["claim_id"], "relation_id": row["relation_id"], "agency_id": row["agency_id"],
            "parent_task_id": row["parent_task_id"], "source_batch_id": row["source_batch_id"],
            "observation_id": oid, "source_url": data["source_url"],
            "source_observed_at": row["observed_at"], "source_sha256": page["sha256"], "evidence": data}


def candidate_selection(store, site_ids=None, *, limit=MAX_SITES):
    """Read-only selection from active claims; no CSV, network or new quota."""
    wanted = _ids(site_ids, limit)
    context, clock, sources = _context(store), datetime.now(timezone.utc), {}
    allowed = set(wanted) if wanted is not None else set(context["groups"])
    proofs = {}
    for row in _claim_rows(store):
        sid = row["site_id"]
        if sid not in allowed or sid in proofs:
            continue
        group = context["groups"][sid]
        if group in context["excluded"] | context["observed"] | context["committed"]:
            continue
        proof = _proof(store, row, context, clock, sources)
        if proof:
            proofs[sid] = proof
    selected, seen = [], set()
    for sid in sorted(proofs):
        proof = proofs[sid]
        if proof["canonical_site_id"] in seen:
            continue
        seen.add(proof["canonical_site_id"])
        selected.append(proof)
        if len(selected) >= limit:
            break
    excluded = []
    for sid in wanted or []:
        group = context["groups"].get(sid)
        reason = ("unknown_site" if group is None else "human_rejected" if group in context["excluded"]
                  else "already_observed" if group in context["observed"]
                  else "already_committed_resume_original_plan" if group in context["committed"]
                  else "no_active_complete_verified_source" if sid not in proofs
                  else "proven_alias_duplicate" if sid not in {item["site_id"] for item in selected} else None)
        if reason:
            excluded.append({"site_id": sid, "reason": reason})
    return {"selections": selected, "excluded": excluded, "network_calls": 0,
            "policy": POLICY, "selection_limit": limit}


def create_plan(store, site_ids=None, *, limit=MAX_SITES):
    """Freeze exact evidence once; repeated explicit selection finds its plan."""
    wanted = _ids(site_ids, limit)
    explicit_id = fingerprint(POLICY, wanted, limit)[:12] if wanted is not None else None
    with store.transaction():
        if explicit_id and store.one("SELECT key FROM metadata WHERE key=?", (_key(explicit_id),)):
            return explicit_id
        selection = candidate_selection(store, wanted, limit=limit)
        invalid = [row for row in selection["excluded"] if row["reason"] != "proven_alias_duplicate"]
        if invalid:
            raise ValueError("Sites non admissibles : " + dumps(invalid))
        seeds = selection["selections"]
        if not seeds:
            raise ValueError("Aucune référence candidate sans observation avec preuve vérifiable")
        plan_id = explicit_id or fingerprint(POLICY, [seed["site_id"] for seed in seeds], limit)[:12]
        if store.one("SELECT key FROM metadata WHERE key=?", (_key(plan_id),)):
            return plan_id
        plan = {"id": plan_id, "policy": POLICY, "state": "pending", "created_at": now(),
                "requested_site_ids": wanted, "site_ids": [seed["site_id"] for seed in seeds],
                "selections": seeds, "selection_limit": limit, "deduplicated": selection["excluded"],
                "max_cost_usd": "0.10", "api_calls_planned": 0,
                "baseline_api_global": store.api_totals(),
                "groups": [{"site_ids": [seed["site_id"] for seed in seeds[index:index + CHILD_SIZE]],
                            "batch_id": None, "state": "pending"}
                           for index in range(0, len(seeds), CHILD_SIZE)]}
        _save(store, plan)
    return plan_id


def _child(store, plan, group):
    if group["batch_id"]:
        return group["batch_id"]
    config = {**DEFAULTS, **LIMITS, "city": "Corpus de références publiques", "queries": [],
              "max_agencies": 0, "max_depth": 0, "max_pages_per_agency": 1,
              "max_projects_per_agency": 1, "max_clients_per_agency": CHILD_SIZE,
              "channel": "candidate_collection", "candidate_collection_policy": POLICY,
              "candidate_collection_plan_id": plan["id"], "selected_site_ids": group["site_ids"]}
    with store.transaction():
        batch_id = store.create_batch(config, source="extension")
        for seed in plan["selections"]:
            if seed["site_id"] not in group["site_ids"]:
                continue
            store.enqueue(batch_id, seed["agency_id"], seed["url"], "client", priority=1,
                          parent_task_id=seed["parent_task_id"],
                          evidence={**seed["evidence"], "observation_id": seed["observation_id"],
                                    "claim_id": seed["claim_id"], "source_sha256": seed["source_sha256"],
                                    "candidate_collection": {"plan_id": plan["id"], "site_id": seed["site_id"],
                                                             "relation_id": seed["relation_id"]}})
        group["batch_id"] = batch_id
        _save(store, plan)
    return batch_id


def _guard_pending(store, plan, group):
    """Honor exclusions added after freezing, without rewriting that evidence."""
    context, sources, clock = _context(store, own_plan=plan["id"]), {}, datetime.now(timezone.utc)
    claims = {row["claim_id"]: row for row in _claim_rows(store)}
    for seed in plan["selections"]:
        if seed["site_id"] not in group["site_ids"]:
            continue
        task = store.one("SELECT id,state FROM tasks WHERE batch_id=? AND agency_id=? AND url=? AND kind='client'",
                         (group["batch_id"], seed["agency_id"], seed["url"]))
        if not task or task["state"] not in {"pending", "running"}:
            continue
        canonical = context["groups"].get(seed["site_id"])
        row = claims.get(seed["claim_id"])
        current = _proof(store, row, context, clock, sources) if row else None
        reason = ("human_rejected" if canonical in context["excluded"]
                  else "already_observed" if canonical in context["observed"]
                  else "already_committed_resume_original_plan" if canonical in context["committed"]
                  else "frozen_source_no_longer_verifiable" if current != seed else None)
        if reason:
            store.db.execute("UPDATE tasks SET state='skipped',error=?,updated_at=? WHERE id=?",
                             (reason, now(), task["id"]))


def report(store, plan_id):
    plan = _load(store, plan_id)
    children = []
    for group in plan["groups"]:
        if group["batch_id"]:
            batch = store.batch(group["batch_id"])
            children.append({"batch_id": batch["id"], "state": batch["state"],
                             "elapsed_seconds": batch["elapsed_seconds"],
                             "http_gets": store.one("SELECT COUNT(*) n FROM http_calls WHERE batch_id=?", (batch["id"],))["n"],
                             "task_states": {row["state"]: row["n"] for row in store.rows(
                                 "SELECT state,COUNT(*) n FROM tasks WHERE batch_id=? GROUP BY state", (batch["id"],))},
                             "observations": store.one("SELECT COUNT(*) n FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.batch_id=?", (batch["id"],))["n"]})
    return {"state": plan["state"], "plan": plan, "children": children, "network_calls": 0,
            "summary": {"planned_sites": len(plan["site_ids"]), "child_batches": len(children),
                        "finished_child_batches": sum(child["state"] in FINISHED for child in children),
                        "observations": sum(child["observations"] for child in children),
                        "http_gets": sum(child["http_gets"] for child in children),
                        "elapsed_seconds": sum(child["elapsed_seconds"] for child in children)}}


def run_plan(store, plan_id, *, collector=collect_page, progress=print, stop_after_batches=None):
    """Resume the same children, budgets and retry counts; never invoke the API."""
    if stop_after_batches is not None and (type(stop_after_batches) is not int or stop_after_batches < 1):
        raise ValueError("stop_after_batches doit être un entier positif")
    plan = _load(store, plan_id)
    if plan["state"] in FINISHED:
        return report(store, plan_id)
    processed = 0
    try:
        plan["state"] = "running"
        with store.transaction():
            _save(store, plan)
        for group in plan["groups"]:
            if group["state"] in FINISHED:
                continue
            child = _child(store, plan, group)
            batch = store.batch(child)
            config = batch["config"]
            if (batch["source"] != "extension" or config.get("candidate_collection_plan_id") != plan_id
                    or config.get("channel") != "candidate_collection"
                    or any(config.get(key) != value for key, value in LIMITS.items())
                    or store.one("SELECT id FROM discoveries WHERE batch_id=? LIMIT 1", (child,))
                    or store.one("SELECT id FROM tasks WHERE batch_id=? AND kind!='client' LIMIT 1", (child,))):
                raise ValueError("Enfant incompatible avec la collecte candidate figée")
            try:
                if batch["state"] not in FINISHED:
                    progress(f"[{plan_id}] références candidates : {child}, {len(group['site_ids'])} site(s)")
                    while True:
                        with store.transaction():
                            _guard_pending(store, plan, group)
                        run_batch(store, child, collector=collector, progress=progress, stop_after=1)
                        if store.batch(child)["state"] != "paused":
                            break
            finally:
                qualify_batch(store, child)
                analyze_front_batch(store, child)
                group["state"] = store.batch(child)["state"]
                with store.transaction():
                    _save(store, plan)
            processed += 1
            if group["state"] not in FINISHED or (stop_after_batches is not None and processed >= stop_after_batches):
                break
        states = {group["state"] for group in plan["groups"]}
        plan["state"] = ("complete" if states <= {"complete"} else "limited" if states <= FINISHED else "paused")
    except KeyboardInterrupt:
        plan["state"] = "interrupted"
        raise
    except Exception:
        plan["state"] = "error"
        raise
    finally:
        with store.transaction():
            _save(store, plan)
    return report(store, plan_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/triage.sqlite3"))
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--site-ids", type=int, nargs="+")
    choice.add_argument("--resume")
    parser.add_argument("--limit", type=int, default=MAX_SITES)
    parser.add_argument("--create-only", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)
    from .cli import runner_lock
    try:
        if args.report and not args.resume:
            raise ValueError("--report exige --resume")
        if args.create_only and args.resume:
            raise ValueError("--create-only accompagne --site-ids")
        with (nullcontext() if args.report else runner_lock(args.db)), Store(args.db, readonly=args.report) as store:
            plan_id = args.resume or create_plan(store, args.site_ids, limit=args.limit)
            print("Collecte candidate : " + plan_id, flush=True)
            result = report(store, plan_id) if args.report or args.create_only else run_plan(
                store, plan_id, progress=lambda message: print(message, flush=True))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if args.report or args.create_only or result["state"] == "complete" else 2
    except (ValueError, OSError) as error:
        print(str(error), flush=True)
        return 2
    except KeyboardInterrupt:
        print("Interruption conservée ; reprendre avec --resume.", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
