"""Review priorities for stored observations, independent of the strict counter.

This view neither visits nor analyses a page body. Missing links stay a separate
low-priority list; a review category is never an outreach or compromise verdict.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
import re
import stat
from urllib.parse import urlsplit

from .monitoring import _snapshot, _text, _url


VERSION = "incident-priorities-1"
GROUPS = {"priority": "Incidents à examiner en priorité", "review": "Redirections et contenus à qualifier",
          "minor_404": "404 et pages manquantes — priorité faible", "maintenance": "Maintenance à recontrôler",
          "unknown": "État ou preuve à compléter"}
RANKS = {key: index for index, key in enumerate(GROUPS)}
MAX_REPORT_BYTES = 2 * 1024 * 1024
MAX_REVIEW_ROWS = 1000
MAX_REVIEW_CASES = 100
_FATAL = re.compile(r"\b(?:fatal error|parse error|recoverable fatal error)\s*:", re.I)
_WARNING = re.compile(r"\b(?:PHP\s+)?(?:warning|notice|deprecated)\s*:", re.I)
_SOFT_SERVER = re.compile(r"\b50[0-9]\b|internal server error|service unavailable|bad gateway|gateway timeout|erreur (?:interne|serveur)", re.I)
_SOFT_MISSING = re.compile(r"\b(?:404|410)\b|page (?:not found|introuvable|non trouv[ée]e)|cette page n['’]existe pas|^not found$", re.I)
_CMS_STATES = {"current_detected", "historical_detected", "path_detected", "alias_historical_detected"}
_MAINTENANCE_CODES = {"maintenance_message", "rendered_maintenance_message"}
_RUNTIME_CODES = {"wordpress_database_error", "wordpress_critical_error", "rendered_database_error_message",
                  "rendered_critical_error_message", "blank_page_with_local_js_exception"}
_REVIEW_CODES = {"external_main_navigation_requested", "external_http_redirect", "hidden_external_link_cluster",
                 "defacement_claim", "rendered_defacement_claim"}
_LIMITS = [
    "Priorités de vérification automatique ; aucune décision de contact commercial n'est créée.",
    "Une erreur, du PHP reçu ou une redirection externe ne démontre pas une compromission ni sa cause.",
    "Les 404 et pages introuvables seules restent de priorité faible, y compris sur contact ou devis ; leur impact peut être revu manuellement.",
    "La preuve WordPress et le constat sont datés séparément ; une preuve historique ne certifie pas l'installation actuelle.",
    "Le rapport strict est un instantané sauvegardé. Les revues de redirection complémentaires restent hors de son compteur.",
]


def _date(value):
    try:
        date = datetime.fromisoformat(value) if isinstance(value, str) else value
        return date if isinstance(date, datetime) and date.tzinfo else None
    except (ValueError, TypeError):
        return None


def _clock(as_of):
    clock = _date(as_of) if as_of is not None else datetime.now(timezone.utc)
    if clock is None:
        raise ValueError("Date de classement avec fuseau requise")
    return clock.astimezone(timezone.utc)


def _items(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _statuses(finding):
    values = []
    for proof in _items(finding.get("evidence")):
        value = proof.get("status")
        if type(value) is int:
            values.append(value)
        if proof.get("kind") in {"http_status", "main_document_http_status"}:
            text = str(proof.get("value", ""))
            if re.fullmatch(r"[1-5][0-9]{2}", text):
                values.append(int(text))
    return values


def _proved_wordpress(case):
    return any(proof.get("state") in _CMS_STATES and isinstance(proof.get("proof"), dict)
               and type(proof["proof"].get("observation_id")) is int and proof["proof"]["observation_id"] > 0
               and _date(proof["proof"].get("observed_at")) is not None
               for proof in _items(case.get("wordpress")))


def classify_case(case):
    """Classify only structured, already detected facts; never scan free text.

    ``case`` has the strict report's ``signals[].findings[]`` shape. Additional
    labels do not modify those facts, their existing category or human reviews.
    """
    if not isinstance(case, dict):
        raise ValueError("Dossier structuré requis")
    counts = Counter({key: 0 for key in ("server_errors", "declared_server_errors", "php_fatal", "php_warnings",
                                       "php_runtime", "runtime_errors", "source_code", "redirects", "missing_pages", "maintenance", "other")})
    reasons = {}
    signals = _items(case.get("signals"))
    findings_seen, maintenance_compatible = 0, True

    def reason(code, label, signal):
        entry = reasons.setdefault(code, {"code": code, "label": label, "observation_ids": [], "urls": []})
        oid, url = signal.get("observation_id"), _url(signal.get("url"))
        if type(oid) is int and oid > 0 and oid not in entry["observation_ids"]:
            entry["observation_ids"].append(oid)
        if url and url not in entry["urls"]:
            entry["urls"].append(url)

    for signal in signals:
        for finding in _items(signal.get("findings")):
            findings_seen += 1
            code = finding.get("code")
            statuses = _statuses(finding)
            evidence = " ".join(str(proof.get("value", "")) for proof in _items(finding.get("evidence")))
            if code in {"http_server_error", "main_document_http_error"} and any(500 <= value <= 599 for value in statuses):
                counts["server_errors"] += 1
                reason("http_5xx", "Réponse serveur HTTP 5xx observée", signal)
                if any(value != 503 for value in statuses):
                    maintenance_compatible = False
            elif code in {"declared_error_page", "rendered_declared_error_page"} and any(
                    _SOFT_SERVER.search(str(proof.get("value", ""))) and not _SOFT_MISSING.search(str(proof.get("value", "")))
                    for proof in _items(finding.get("evidence"))):
                counts["declared_server_errors"] += 1
                reason("declared_server_error", "Message de page d'erreur serveur affiché", signal)
                maintenance_compatible = False
            elif code in _RUNTIME_CODES:
                counts["runtime_errors"] += 1
                reason("runtime_error", "Erreur d'exécution ou erreur critique affichée", signal)
                maintenance_compatible = False
            elif code == "php_runtime_error":
                if _FATAL.search(evidence):
                    counts["php_fatal"] += 1
                    reason("php_fatal", "Erreur fatale ou de syntaxe PHP affichée", signal)
                elif _WARNING.search(evidence) or any(p.get("kind") == "visible_php_diagnostic" for p in _items(finding.get("evidence"))):
                    counts["php_warnings"] += 1
                    reason("php_warnings", "Avertissements PHP affichés — impact à vérifier", signal)
                else:
                    counts["php_runtime"] += 1
                    reason("php_runtime", "Diagnostic d'exécution PHP affiché", signal)
                maintenance_compatible = False
            elif code == "php_source_exposed":
                counts["source_code"] += 1
                reason("php_source", "Source PHP reçue en clair — configuration à vérifier", signal)
                maintenance_compatible = False
            elif code in _REVIEW_CODES:
                if code in {"external_main_navigation_requested", "external_http_redirect"}:
                    counts["redirects"] += 1
                    reason("external_redirect", "Navigation vers un autre hôte — légitimité à vérifier", signal)
                else:
                    counts["other"] += 1
                    reason("content_review", "Signal éditorial ou contenu à qualifier", signal)
                maintenance_compatible = False
            elif ((code in {"http_page_missing", "main_document_http_error"} and any(value in {404, 410} for value in statuses))
                  or (code in {"declared_error_page", "rendered_declared_error_page"} and _SOFT_MISSING.search(evidence))):
                counts["missing_pages"] += 1
                reason("missing_page", "Page introuvable ou HTTP 404/410", signal)
                maintenance_compatible = False
            elif code in _MAINTENANCE_CODES:
                counts["maintenance"] += 1
                reason("maintenance", "Déclaration de maintenance observée", signal)
            else:
                counts["other"] += 1
                reason("unclassified", "Autre signal ou preuve incomplète", signal)
                maintenance_compatible = False

    from .repair_reporting import _matching_context, _only_server_503
    only_declared = bool(case.get("only_declared_maintenance") is True and signals
                         and all(_only_server_503(signal) and _matching_context(signal, case.get("maintenance_declarations"))
                                 for signal in signals))
    strong = sum(counts[key] for key in ("declared_server_errors", "php_fatal", "php_warnings", "php_runtime", "runtime_errors", "source_code"))
    if maintenance_compatible and findings_seen and (only_declared or counts["maintenance"]):
        group = "maintenance"
    elif strong or counts["server_errors"]:
        group = "priority"
    elif counts["redirects"] or any(key in reasons for key in ("content_review",)):
        group = "review"
    elif counts["missing_pages"] and counts["missing_pages"] == findings_seen:
        group = "minor_404"
    else:
        group = "unknown"
    return {"version": VERSION, "group": group, "group_label": GROUPS[group], "rank": RANKS[group],
            "reasons": list(reasons.values()), "counts": dict(counts), "wordpress_proved": _proved_wordpress(case),
            "needs_human_review": True, "outreach_candidate": False,
            "contact_policy": "Ne pas proposer de contact automatiquement pour des 404 seules." if group == "minor_404"
                              else "Vérification humaine et impact à confirmer avant tout contact."}


def _saved_report(store):
    handles = []
    try:
        fd = os.open(store.path.resolve().parent, os.O_RDONLY | os.O_DIRECTORY)
        handles.append(fd)
        for component in ("exports", "repairs"):
            fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            handles.append(fd)
        fd = os.open("repairs.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        handles.append(fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REPORT_BYTES:
            return None
        raw = os.read(fd, MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            return None
        report = json.loads(raw)
        if not isinstance(report, dict) or not isinstance(report.get("sites"), list) or _date(report.get("generated_at")) is None:
            return None
        return report
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    finally:
        for fd in reversed(handles):
            os.close(fd)


def _site_scope(store):
    from .anomaly_campaign import _groups
    sites = store.rows("SELECT id site_id,identity_key site FROM sites")
    groups = _groups(store, sites)
    rejected = store.rows("SELECT r.site_id FROM relations r JOIN reviews v "
        "ON v.id=(SELECT MAX(id) FROM reviews WHERE relation_id=r.id) WHERE v.decision='rejected'")
    rejected += store.rows("SELECT t.site_id FROM business_targets t JOIN business_reviews v "
        "ON v.id=(SELECT MAX(id) FROM business_reviews WHERE target_id=t.id) WHERE v.decision='rejected'")
    return groups, {groups.get(row["site_id"], row["site_id"]) for row in rejected}


def _root_url(url):
    try:
        parsed = urlsplit(url)
        return parsed.path in {"", "/"} and not parsed.query and parsed.scheme in {"http", "https"}
    except (ValueError, TypeError):
        return False


def _root_wordpress(store, site, clock):
    # Only structured qualifications on this exact known origin's root. No raw
    # body is loaded; a later demonstrated other CMS suppresses old WP proof.
    rows = store.rows("""SELECT a.observation_id,o.observed_at,t.url,json_extract(a.result_json,'$.cms') cms
        FROM tasks t JOIN observations o ON o.task_id=t.id JOIN technical_analyses a ON a.observation_id=o.id
        WHERE t.url IN (?,?) AND a.id=(SELECT MAX(id) FROM technical_analyses WHERE observation_id=o.id)
        ORDER BY o.observed_at DESC,o.id DESC LIMIT 10""", (site, site.rstrip("/") + "/"))
    for row in rows:
        try:
            cms = json.loads(row["cms"] or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(cms, dict):
            continue
        if (at := _date(row["observed_at"])) is None or at > clock:
            continue
        if cms.get("state") != "detected":
            continue
        if cms.get("name") != "WordPress":
            return None
        if not cms.get("evidence") or _date(row["observed_at"]) is None:
            continue
        return {"state": "historical_detected", "proof": {
            "observation_id": row["observation_id"], "observed_at": row["observed_at"], "url": row["url"],
            "state": "detected", "evidence": cms["evidence"][:5]}}
    return None


def _redirect_reviews(store, report, clock, hours, groups, excluded):
    allowed = {value for value in report.get("eligible_wordpress_site_ids", []) if type(value) is int and value > 0}
    existing = {sid: case for case in _items(report.get("sites")) for sid in case.get("site_ids", []) if type(sid) is int}
    existing_groups = {groups.get(sid, sid): case for sid, case in existing.items()}
    allowed.update(existing)
    if not allowed:
        return [], False
    rows = store.rows("""SELECT a.id,a.site_id,a.url,a.destination,a.status,o.id observation_id,o.observed_at,t.url requested_url
        FROM aliases a JOIN observations o ON o.id=a.observation_id JOIN tasks t ON t.id=o.task_id
        WHERE o.observed_at>=? AND o.observed_at<=? ORDER BY a.id DESC LIMIT ?""",
        ((clock - timedelta(hours=hours)).isoformat(timespec="seconds"), clock.isoformat(timespec="seconds"), MAX_REVIEW_ROWS))
    cases, proofs, seen = {}, {}, set()
    for row in rows:
        sid = row["site_id"]
        source, destination, requested = _url(row["url"]), _url(row["destination"]), _url(row["requested_url"])
        if sid not in allowed or not source or not destination or not _root_url(requested):
            continue
        if (urlsplit(source).hostname or "").removeprefix("www.") == (urlsplit(destination).hostname or "").removeprefix("www."):
            continue
        if groups.get(sid, sid) in excluded:
            continue
        latest = store.one("SELECT o.id FROM observations o JOIN tasks t ON t.id=o.task_id WHERE t.url=? "
                           "ORDER BY o.observed_at DESC,o.id DESC LIMIT 1", (requested,))
        if not latest or latest["id"] != row["observation_id"] or (sid, row["observation_id"], destination) in seen:
            continue
        if sid not in proofs:
            site = store.one("SELECT identity_key FROM sites WHERE id=?", (sid,))
            proofs[sid] = (site, _root_wordpress(store, site["identity_key"], clock)) if site else (None, None)
        site, wordpress = proofs[sid]
        old = existing.get(sid) or existing_groups.get(groups.get(sid, sid))
        if old:
            wordpress = next((p for p in _items(old.get("wordpress")) if p.get("state") in _CMS_STATES), wordpress)
        if not wordpress or not site:
            continue
        canonical = old["canonical_site_id"] if old else groups.get(sid, sid)
        if canonical not in cases and len(cases) >= MAX_REVIEW_CASES:
            break
        case = cases.setdefault(canonical, {"canonical_site_id": canonical, "site_ids": [sid],
            "sites": [site["identity_key"]], "roles": old.get("roles", []) if old else ["client"],
            "wordpress": [wordpress], "signals": [], "origin": "redirect_review"})
        signal = {"site_id": sid, "url": requested, "observed_at": row["observed_at"],
                  "observation_id": row["observation_id"], "channel": "http_redirect", "link_proofs": [],
                  "findings": [{"code": "external_http_redirect", "category": "review", "confidence": "weak",
                    "summary": "Redirection HTTP vers un autre hôte observée ; destination non suivie, cause et légitimité à vérifier.",
                    "evidence": [{"kind": "http_redirect", "locator": "response/Location", "url": source,
                                  "destination": destination, "status": row["status"], "alias_id": row["id"],
                                  "value": f"HTTP {row['status']} vers {destination}"}]}]}
        case["signals"].append(signal)
        seen.add((sid, row["observation_id"], destination))
    return list(cases.values()), len(rows) >= MAX_REVIEW_ROWS or len(cases) >= MAX_REVIEW_CASES


def _compact_case(case, classification):
    signals = []
    for signal in _items(case.get("signals"))[:10]:
        findings = []
        for finding in _items(signal.get("findings"))[:6]:
            evidence = []
            for proof in _items(finding.get("evidence"))[:3]:
                item = {key: _text(proof.get(key), 400) for key in ("kind", "locator", "value") if proof.get(key) is not None}
                for key in ("url", "destination", "requested_url", "source_url"):
                    if _url(proof.get(key)):
                        item[key] = _url(proof[key])
                if type(proof.get("status")) is int:
                    item["status"] = proof["status"]
                evidence.append(item)
            findings.append({"code": _text(finding.get("code"), 80), "summary": _text(finding.get("summary"), 500), "evidence": evidence})
        oid = signal.get("observation_id")
        signals.append({"url": _url(signal.get("url")), "observed_at": signal.get("observed_at"),
                        "observation_id": oid if type(oid) is int and oid > 0 else None,
                        "channel": _text(signal.get("channel"), 50), "findings": findings,
                        "details_url": f"/api/monitor/observation?id={oid}" if type(oid) is int and oid > 0 and signal.get("channel") != "browser" else None,
                        "publication_proofs": [{key: _text(edge.get("evidence", {}).get(key), 400)
                            for key in ("kind", "source_url", "source_observed_at", "anchor", "href_exact", "source_observation_id")
                            if edge.get("evidence", {}).get(key) is not None}
                            for edge in _items(signal.get("link_proofs"))[:3] if isinstance(edge.get("evidence"), dict)]})
    wordpress = []
    for value in _items(case.get("wordpress"))[:4]:
        proof = value.get("proof") if isinstance(value.get("proof"), dict) else {}
        wordpress.append({"site_id": value.get("site_id"), "state": _text(value.get("state"), 50),
                          "observation_id": proof.get("observation_id"), "observed_at": proof.get("observed_at"),
                          "url": _url(proof.get("url"))})
    roles = case.get("roles") if isinstance(case.get("roles"), list) else []
    return {"canonical_site_id": case["canonical_site_id"], "site_ids": [sid for sid in case.get("site_ids", [])[:100] if type(sid) is int and sid > 0],
            "sites": [_url(site) for site in case.get("sites", [])[:4] if _url(site)],
            "roles": [_text(role, 50) for role in roles[:4] if isinstance(role, str)], "wordpress": wordpress,
            "classification": classification, "signals": signals, "signal_count": len(_items(case.get("signals"))),
            "signals_truncated": len(_items(case.get("signals"))) > 10, "origin": case.get("origin", "strict_report"),
            "included_in_strict_report": case.get("included_in_strict_report", True)}


def _incident_catalog(store, *, group="all", limit=25, offset=0, as_of=None):
    """Read a bounded saved-report page and up to 100 root redirect reviews.

    Added root redirect reviews use only transport rows and structured CMS
    qualifications. They never increase the saved strict anomaly counter.
    """
    if not isinstance(group, str) or group not in {"all", *GROUPS} or type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 100000:
        raise ValueError("Filtre ou pagination d'incidents invalide")
    clock = _clock(as_of)
    result = {"version": VERSION, "available": False, "generated_at": clock.isoformat(timespec="seconds"),
              "report_generated_at": None, "counts": {key: 0 for key in GROUPS}, "group_labels": GROUPS,
              "total": 0, "offset": offset, "next_offset": None, "cases": [], "network_calls": 0,
              "raw_html_included": False, "strict_report_count": 0, "outside_strict_count": 0,
              "limitations": list(_LIMITS)}
    report = _saved_report(store)
    if report is None:
        return {**result, "unavailable_reason": "report_unavailable"}
    hours = report.get("max_age_hours", 48)
    if type(hours) is not int or not 1 <= hours <= 168 or _date(report["generated_at"]) > clock:
        return {**result, "unavailable_reason": "report_format"}
    presentation = report.get("repair_presentation", {})
    if not isinstance(presentation, dict) or any(not isinstance(case, dict) for case in report["sites"]):
        return {**result, "unavailable_reason": "report_format"}
    profiles = {p.get("canonical_site_id"): p for p in _items(presentation.get("cases"))}
    groups, excluded = _site_scope(store)
    cases = {}
    cutoff = clock - timedelta(hours=hours)
    for original in _items(report.get("sites")):
        canonical = original.get("canonical_site_id")
        if type(canonical) is not int or canonical < 1 or not isinstance(original.get("sites"), list) or not isinstance(original.get("site_ids"), list):
            return {**result, "unavailable_reason": "report_format"}
        ids = [sid for sid in original["site_ids"] if type(sid) is int and sid > 0]
        if any(groups.get(sid, sid) in excluded for sid in ids):
            continue
        signals = [signal for signal in _items(original.get("signals"))
                   if (at := _date(signal.get("observed_at"))) is not None and cutoff <= at <= clock]
        if not signals:
            continue
        profile = profiles.get(canonical, {})
        cases[canonical] = {**original, "signals": signals, "origin": "strict_report", "included_in_strict_report": True,
                            "only_declared_maintenance": profile.get("only_declared_maintenance"),
                            "maintenance_declarations": profile.get("maintenance_declarations", [])}
    extra, truncated = _redirect_reviews(store, report, clock, hours, groups, excluded)
    for case in extra:
        canonical = case["canonical_site_id"]
        if canonical in cases:
            current = cases[canonical]
            current["signals"] = current["signals"] + case["signals"]
        else:
            cases[canonical] = {**case, "included_in_strict_report": False}
    classified = []
    for case in cases.values():
        classification = classify_case(case)
        if not classification["wordpress_proved"] or not any(
                value.get("state") in _CMS_STATES and isinstance(value.get("proof"), dict)
                and (at := _date(value["proof"].get("observed_at"))) is not None and at <= clock
                for value in _items(case.get("wordpress"))):
            classification.update(group="unknown", group_label=GROUPS["unknown"], rank=RANKS["unknown"])
        result["counts"][classification["group"]] += 1
        result["strict_report_count"] += bool(case.get("included_in_strict_report"))
        result["outside_strict_count"] += not case.get("included_in_strict_report")
        if group == "all" or classification["group"] == group:
            classified.append((case, classification))
    classified.sort(key=lambda pair: (pair[1]["rank"], -max((_date(s["observed_at"]).timestamp() for s in pair[0]["signals"]), default=0), pair[0]["canonical_site_id"]))
    result.update(available=True, report_generated_at=report["generated_at"], total=len(classified),
                  report_stale=_date(report["generated_at"]) < cutoff, review_scan_truncated=truncated,
                  max_age_hours=hours)
    result["cases"] = [_compact_case(case, classification) for case, classification in classified[offset:offset + limit]]
    reached = offset + len(result["cases"])
    result["next_offset"] = reached if reached < len(classified) else None
    if truncated:
        result["limitations"].append("Revues complémentaires bornées aux racines récemment redirigées ; toutes les redirections historiques ne sont pas parcourues.")
    return result


def incident_catalog(store, *, group="all", limit=25, offset=0, as_of=None):
    """Consistent read-only catalogue; no collector lock or write is acquired."""
    with _snapshot(store):
        return _incident_catalog(store, group=group, limit=limit, offset=offset, as_of=as_of)
