"""Présentation prioritaire des dossiers WordPress stricts déjà établis.

Le classement est une aide de revue : il ne produit ni preuve nouvelle, ni score
de vulnérabilité, ni diagnostic de formulaire, de maintenance ou de compromission.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
from html import escape
import io
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from .anomaly_campaign import wordpress_anomaly_report
from .exporting import atomic_write, safe_cell
from .front_analysis import (
    MAX_ERROR_PAGE_CHARS, _DISCUSSION, _EDITORIAL_TITLE, _LimitReached,
    _MAINTENANCE, _TextPage, _clean, _primary_message,
)
from .target_reporting import _finding_category, _url_html
from .technology import analyze_observation


VERSION = "repair-report-2"
CATEGORIES = (
    ("server_runtime", "1 · Erreur serveur ou d’exécution"),
    ("important_page", "2 · Contact, devis, réservation, commande ou prestation en erreur"),
    ("other_page", "3 · Autres pages ou liens en erreur"),
    ("declared_maintenance", "Indisponibilité déclarée à recontrôler"),
    ("other_public", "Autres signaux publics à examiner"),
)
LABELS = dict(CATEGORIES)
_CMS_UI = {
    "current_detected": "WordPress détecté",
    "historical_detected": "Preuve historique de WordPress",
    "path_detected": "WordPress détecté sur une page",
    "alias_historical_detected": "Preuve WordPress via un alias",
    "probable": "WordPress probable",
    "not_proved": "WordPress non établi",
    "currently_other_cms": "Autre CMS observé actuellement",
}
_ROLES_UI = {"client": "Site client", "agency": "Site d’agence"}
_CHANNELS_UI = {"client_html": "Page du site", "path_check": "Lien public vérifié",
                "agency_html": "Page d’agence", "browser": "Rendu navigateur"}
_BUSINESS = (
    ("contact", r"\b(?:contact(?:s|ez)?|contacter)\b"),
    ("devis", r"\b(?:devis|estimation|estimate|quote)\b"),
    ("réservation", r"\b(?:reservation|reservations|reserver|booking|book|rendez[\s_-]*vous|appointment)\b"),
    ("commande", r"\b(?:commande|commandes|commander|order|orders)\b"),
    ("prestation", r"\b(?:prestation|prestations|service|services|offre|offres)\b"),
)
_LEGAL = re.compile(r"\b(?:mentions|legales?|confidentialite|cookies?|privacy|terms|conditions|imprint)\b")
_LIMITATIONS = [
    "Classement de revue selon les constats et les URL/libellés de liens déjà fournis ; ce classement ne mesure pas la gravité ni la valeur commerciale.",
    "Une URL touchée n’établit pas un formulaire bloqué ni une panne générale ; rendu, interactions et fonctionnement complet restent à vérifier.",
    "La preuve WordPress est datée et distincte du constat. Un CMS historique ou transmis par alias laisse le CMS actuel indéterminé.",
    "Observation ne signifie pas cause : aucune vulnérabilité, compromission ou maintenance actuelle n’est déduite.",
    "Les rôles client/agence sont ceux du rapport source ; aucune relation commerciale supplémentaire n’est créée.",
    "Une déclaration de maintenance sous HTTP 503 n’établit ni une panne durable ni son caractère prévu ; son échéance reste à recontrôler.",
]
_HTTP_CHANNELS = {"client_html", "path_check", "agency_html"}
_CONTEXT_VERSION = "declared-maintenance-1"
_MAX_CONTEXT_HTML = 65536


def _same_http_host(first, second):
    try:
        urls = (first, second)
        parsed = [urlsplit(value) for value in urls]
        return (all(isinstance(value, str) and not any(ord(char) < 32 for char in value) for value in urls)
                and all(part.scheme in {"http", "https"} and part.hostname
                        and part.username is None and part.password is None
                        and part.port in {None, 80, 443} for part in parsed)
                and parsed[0].hostname == parsed[1].hostname)
    except (ValueError, TypeError, UnicodeError):
        return False


def _date(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def _body_digest(page):
    text = page.get("text")
    if not isinstance(text, str):
        return None
    charset = re.search(r"charset\s*=\s*[\"']?([\w-]+)", page.get("content_type") or "", re.I)
    try:
        try:
            body = text.encode(charset.group(1) if charset else "utf-8")
        except LookupError:
            body = text.encode("utf-8")
    except UnicodeError:
        return None
    return hashlib.sha256(body).hexdigest()


class _MaintenancePage(_TextPage):
    def __init__(self, source_url):
        super().__init__(source_url)
        self.declared_title = []
        self.prologue_records = []

    def handle_data(self, data):
        current = self.stack[-1] if self.stack else {}
        if (any(node["tag"] == "title" for node in self.stack)
                and not any(current.get(key) for key in ("hidden", "inert", "editorial", "php_editorial"))):
            self.declared_title.append(data)
            if sum(map(len, self.declared_title)) > 800:
                self._limit("maintenance_title_limit")
        before = len(self.runtime)
        super().handle_data(data)
        if not any(node["tag"] in {"h2", "h3", "h4", "h5", "h6"} for node in self.stack):
            self.prologue_records.extend(self.runtime[before:])


def _maintenance_declaration(page):
    """Read only a complete short visible declaration, not an example or log."""
    content_type = (page.get("content_type") or "").lower()
    if (not isinstance(page.get("text"), str) or len(page["text"]) > _MAX_CONTEXT_HTML
            or content_type and "html" not in content_type and "text/plain" not in content_type):
        return None
    parser = _MaintenancePage(page.get("final_url"))
    try:
        parser.feed(page["text"])
        parser.close()
    except _LimitReached:
        return None
    visible = _clean(" ".join(parser.visible), MAX_ERROR_PAGE_CHARS + 1)
    title = _clean(" ".join(parser.declared_title), 801)
    if (parser.limits or not visible or len(visible) > MAX_ERROR_PAGE_CHARS
            or _EDITORIAL_TITLE.search(visible + " " + title) or _DISCUSSION.search(visible)):
        return None
    prominent = [(title, "document/title")] + [(_clean(" ".join(node["text"])), node["locator"])
        for node in parser.headings if not node["hidden"] and not node["inert"] and not node["editorial"] and not node["php_editorial"]]
    for text, locator in prominent:
        if _primary_message(_MAINTENANCE, text):
            return {"text": text, "locator": locator}
    records = [record for record in parser.prologue_records if record in parser.main_php_runtime]
    runtime = _clean(" ".join(text for text, _ in records), MAX_ERROR_PAGE_CHARS)
    if _primary_message(_MAINTENANCE, runtime):
        return {"text": runtime, "locator": next((locator for text, locator in records
                if _MAINTENANCE.search(text)), "document/text")}
    return None


def context_from_store(store, report):
    """Read matching HTTP observations; return a JSON-safe list of contexts.

    The stored byte hash is independently reconstructed. Optional hashes already
    carried by a signal must agree too. No SQL mutation, collection or reanalysis
    of the strict report is performed; an unverifiable context is omitted.
    """
    contexts, clock = [], datetime.now(timezone.utc)
    for case in report.get("sites", []):
        for signal in case.get("signals", []):
            oid = signal.get("observation_id")
            if type(oid) is not int or signal.get("channel") not in _HTTP_CHANNELS:
                continue
            row = store.one("SELECT o.observed_at,o.raw_expires_at,o.page_json,t.url FROM observations o JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (oid,))
            if not row:
                continue
            page = json.loads(row["page_json"])
            observed, expires = _date(row["observed_at"]), _date(row["raw_expires_at"])
            if (page.get("status") != 503 or page.get("profile") != "direct" or page.get("error")
                    or page.get("raw_expired") or page.get("compressed") or page.get("truncated")
                    or page.get("external_redirect") or page.get("challenge") or observed is None or observed > clock
                    or expires is None or expires <= clock or row["url"] != signal.get("url")
                    or page.get("requested_url") != signal.get("url")
                    or page.get("fetched_at") != row["observed_at"] or row["observed_at"] != signal.get("observed_at")):
                continue
            if not _same_http_host(page["requested_url"], page.get("final_url")):
                continue
            digest = _body_digest(page)
            if (digest is None or page.get("sha256") != digest
                    or any(signal.get(key) not in {None, digest} for key in ("sha256", "observation_sha256"))):
                continue
            public = analyze_observation(page)["public_state"]
            if public.get("state") != "http_error" or public.get("coverage") != "complete":
                continue
            declaration = _maintenance_declaration(page)
            if not declaration:
                continue
            context = {"version": _CONTEXT_VERSION, "kind": "declared_maintenance", "observation_id": oid,
                       "channel": signal["channel"], "url": signal["url"], "source_url": page["final_url"],
                       "observed_at": signal["observed_at"], "sha256": digest, "status": 503,
                       "body_sha_verified": True, "declaration": declaration,
                       "retry_after": page.get("retry_after"),
                       "retry_after_state": "captured" if page.get("retry_after") is not None else "unknown_not_captured"}
            if context not in contexts:
                contexts.append(context)
    return contexts


def _matching_context(signal, observation_context):
    for context in observation_context or []:
        if (context.get("version") == _CONTEXT_VERSION and context.get("kind") == "declared_maintenance"
                and context.get("body_sha_verified") is True and context.get("status") == 503
                and signal.get("channel") in _HTTP_CHANNELS
                and _same_http_host(context.get("url"), context.get("source_url"))
                and all(context.get(key) == signal.get(key) for key in ("observation_id", "channel", "url", "observed_at"))
                and re.fullmatch(r"[0-9a-f]{64}", _text(context.get("sha256")))
                and all(signal.get(key) in {None, context["sha256"]} for key in ("sha256", "observation_sha256"))
                and _primary_message(_MAINTENANCE, (context.get("declaration") or {}).get("text", ""))):
            return context
    return None


def _only_server_503(signal):
    findings = signal.get("findings", [])
    return bool(findings) and all(finding.get("code") == "http_server_error"
        and any(proof.get("status") == 503 or str(proof.get("value")) == "503"
                for proof in finding.get("evidence", [])) for finding in findings)


def _text(value):
    return str(value if value is not None else "")


def _link(value):
    value = _text(value)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return escape(value)
    return _url_html(value)


def _normalized(value):
    value = unicodedata.normalize("NFKD", _text(value).casefold())
    return "".join(char for char in value if not unicodedata.combining(char)).replace("_", "-")


def _published(signal):
    return [edge.get("evidence", {}) for edge in signal.get("link_proofs", [])
            if edge.get("evidence", {}).get("kind") == "published_internal_link"]


def _business_context(signal):
    """A URL/anchor label is an inference about the page, not its functioning."""
    contexts = []
    try:
        path = _normalized(unquote(urlsplit(_text(signal.get("url"))).path))
    except (ValueError, UnicodeError):
        path = ""
    if not _LEGAL.search(path):
        for function, pattern in _BUSINESS:
            if re.search(pattern, path):
                contexts.append({"function": function, "basis": "url_path", "value": signal.get("url")})
    for proof in _published(signal):
        if proof.get("url") != signal.get("url"):
            continue
        anchor = _normalized(proof.get("anchor"))
        if _LEGAL.search(path) or _LEGAL.search(anchor):
            continue
        for function, pattern in _BUSINESS:
            if re.search(pattern, anchor):
                context = {"function": function, "basis": "published_anchor", "value": proof.get("anchor"),
                           "source_url": proof.get("source_url"), "source_observed_at": proof.get("source_observed_at"),
                           "source_sha256": proof.get("source_sha256"), "locator": proof.get("locator")}
                if context not in contexts:
                    contexts.append(context)
    return contexts


def _unique_append(values, additions):
    for value in additions:
        if value not in values:
            values.append(value)


def _coalesce(report):
    """Use the upstream canonical ID; never derive a new alias or identity."""
    cases = {}
    for index, source in enumerate(report.get("sites", [])):
        canonical = source.get("canonical_site_id")
        if type(canonical) is not int or canonical < 1:
            raise ValueError("Chaque dossier doit fournir son identifiant canonique établi")
        case = cases.setdefault(canonical, {"canonical_site_id": canonical, "site_ids": [], "sites": [],
                                           "roles": [], "wordpress": [], "signals": [], "source_case_indexes": []})
        case["source_case_indexes"].append(index)
        for key in ("site_ids", "sites", "roles", "wordpress", "signals"):
            _unique_append(case[key], source.get(key, []))
    return list(cases.values())


def _profile(case, observation_context=None):
    kinds, contexts = set(), []
    for signal in case["signals"]:
        categories = {_finding_category(finding) for finding in signal.get("findings", [])}
        if "server_runtime" in categories:
            kinds.add("server_runtime")
        missing = bool(categories & {"http_404_410", "declared_http_200"})
        business = _business_context(signal) if missing else []
        if missing:
            kinds.add("important_page" if business else "other_page")
        if categories - {"server_runtime", "http_404_410", "declared_http_200"}:
            kinds.add("other_public")
        if business:
            contexts.append({"url": signal.get("url"), "inferred_from": business})
    ordered = [key for key, _ in CATEGORIES if key in kinds] or ["other_public"]
    urls = list(dict.fromkeys(_text(signal.get("url")) for signal in case["signals"]))
    count = len(urls)
    scope = ("Une seule URL signalée" if count == 1 else f"{count} URL distinctes signalées")
    declarations = [context for signal in case["signals"]
                    if (context := _matching_context(signal, observation_context)) is not None]
    only_declared_maintenance = bool(case["signals"]) and all(
        _only_server_503(signal) and _matching_context(signal, observation_context) is not None
        for signal in case["signals"])
    if only_declared_maintenance:
        ordered = ["declared_maintenance"]
    return {"canonical_site_id": case["canonical_site_id"], "site_ids": case["site_ids"], "sites": case["sites"],
            "roles": case["roles"], "category": ordered[0], "categories": ordered,
            "url_count": count, "urls": urls, "scope": scope,
            "business_contexts": contexts, "source_case_indexes": case["source_case_indexes"],
            "maintenance_declarations": deepcopy(declarations), "only_declared_maintenance": only_declared_maintenance}


def prepare_repair_report(report, *, observation_context=None):
    """Add presentation metadata while retaining every original evidence field."""
    result = deepcopy(report)
    cases = _coalesce(result)
    profiles = sorted((_profile(case, observation_context) for case in cases),
                      key=lambda row: (list(LABELS).index(row["category"]), row["canonical_site_id"]))
    result["repair_presentation"] = {
        "version": VERSION, "count": len(profiles),
        "single_url_sites": sum(row["url_count"] == 1 for row in profiles),
        "role_counts": {role: sum(role in row["roles"] for row in profiles) for role in ("client", "agency")},
        "groups": [{"category": key, "label": label,
                    "canonical_site_ids": [row["canonical_site_id"] for row in profiles if row["category"] == key]}
                   for key, label in CATEGORIES],
        "cases": profiles, "limitations": list(_LIMITATIONS),
    }
    return result


def _joined(values):
    return " | ".join(dict.fromkeys(_text(value) for value in values))


def _site_count(count):
    return str(count) + (" site" if count == 1 else " sites")


def _csv(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in rows:
        writer.writerow([safe_cell(value) for value in row])
    return stream.getvalue()


def _proof_html(wordpress):
    proof = wordpress.get("proof") or {}
    state = _text(wordpress.get("state"))
    body = '<p><strong>' + escape(_CMS_UI.get(state, "État WordPress à vérifier")) + '</strong> · ' + _link(proof.get("url"))
    body += '<br><small>' + escape(_text(proof.get("observed_at"))) + ' · observation ' + escape(_text(proof.get("observation_id"))) + '</small></p>'
    if "historical" in state:
        body += '<p>Preuve historique ; CMS actuel indéterminé.</p>'
    if proof.get("evidence"):
        body += '<details><summary>Indices WordPress conservés</summary><ul>'
        for item in proof["evidence"]:
            body += '<li>' + escape(_text(item.get("kind"))) + ' : ' + escape(_text(item.get("value")))
            body += ' <small>' + escape(_text(item.get("locator"))) + '</small></li>'
        body += '</ul></details>'
    return body


def _signal_html(signal, observation_context=None):
    body = '<section class="signal"><h4>' + _link(signal.get("url")) + '</h4><small>'
    body += escape(_text(signal.get("observed_at"))) + ' · observation ' + escape(_text(signal.get("observation_id")))
    body += ' · ' + escape(_CHANNELS_UI.get(signal.get("channel"), "Observation publique")) + '</small>'
    context = _matching_context(signal, observation_context)
    if context:
        body += '<p><strong>Déclaration de maintenance observée</strong> : ' + escape(context["declaration"]["text"])
        body += '<br><small>' + escape(context["observed_at"]) + ' · SHA-256 ' + escape(context["sha256"])
        body += ' · source ' + _link(context["source_url"]) + '</small></p>'
        body += '<p>Durée et caractère prévu non établis. Retry-After : '
        body += (escape(_text(context["retry_after"])) if context["retry_after_state"] == "captured"
                 else 'inconnu, en-tête non capturé') + '.</p>'
    for finding in signal.get("findings", []):
        body += '<p>' + escape(_text(finding.get("summary"))) + '</p>'
        if finding.get("evidence"):
            body += '<details><summary>Preuve du constat</summary><ul>'
            for item in finding["evidence"]:
                body += '<li>' + escape(_text(item.get("value", item.get("status")))) + ' <small>'
                body += escape(_text(item.get("locator"))) + '</small></li>'
            body += '</ul></details>'
    proofs = _published(signal)
    if proofs:
        body += '<details open><summary>Liens publiés et leurs sources</summary><ul>'
        for proof in proofs:
            body += '<li>' + _link(proof.get("source_url")) + '<br>Libellé : ' + escape(_text(proof.get("anchor")))
            body += ' · href exact : ' + escape(_text(proof.get("href_exact"))) + '<br><small>'
            body += escape(_text(proof.get("source_observed_at"))) + ' · SHA-256 ' + escape(_text(proof.get("source_sha256")))
            body += ' · ' + escape(_text(proof.get("locator"))) + '</small></li>'
        body += '</ul></details>'
    else:
        body += '<p>Aucune source de lien publiée détaillée dans ce signal ; consulter sa provenance dans le JSON.</p>'
    return body + '</section>'


def export_repair_report(report, output, *, observation_context=None):
    """Export a supplied checkpoint: no database, network or new analysis."""
    result = prepare_repair_report(report, observation_context=observation_context)
    presentation = result["repair_presentation"]
    cases = {case["canonical_site_id"]: case for case in _coalesce(result)}
    profiles = {case["canonical_site_id"]: case for case in presentation["cases"]}
    sites_rows = [["site_id_canonique", "identites_site", "sites", "roles", "priorite", "portee",
                   "nombre_urls", "urls_exactes", "dates_constats", "wordpress_etats", "wordpress_sources", "wordpress_dates"]]
    signal_rows = [["site_id_canonique", "priorite", "url_exacte", "date_constat", "observation_id", "canal",
                    "constats", "sources_liens_json", "wordpress_preuves_json", "contexte_observation_json"]]
    for profile in presentation["cases"]:
        case = cases[profile["canonical_site_id"]]
        sites_rows.append([case["canonical_site_id"], _joined(case["site_ids"]), _joined(case["sites"]), _joined(case["roles"]),
                           LABELS[profile["category"]], profile["scope"], profile["url_count"], _joined(profile["urls"]),
                           _joined(signal.get("observed_at") for signal in case["signals"]),
                           _joined(proof.get("state") for proof in case["wordpress"]),
                           _joined((proof.get("proof") or {}).get("url") for proof in case["wordpress"]),
                           _joined((proof.get("proof") or {}).get("observed_at") for proof in case["wordpress"])])
        for signal in case["signals"]:
            signal_rows.append([case["canonical_site_id"], LABELS[profile["category"]], signal.get("url"),
                                signal.get("observed_at"), signal.get("observation_id"), signal.get("channel"),
                                _joined(finding.get("summary") for finding in signal.get("findings", [])),
                                json.dumps(_published(signal), ensure_ascii=False), json.dumps(case["wordpress"], ensure_ascii=False),
                                json.dumps(_matching_context(signal, observation_context), ensure_ascii=False)])
    body = '<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>WordPress · vérifications prioritaires</title><style>body{font:16px system-ui;color:#193347;background:#f4f7f9;max-width:1100px;margin:30px auto;padding:0 18px}article{background:white;border-left:5px solid #c8742d;padding:20px;margin:20px 0;overflow-wrap:anywhere}.signal{background:#fff6e9;padding:12px;margin:12px 0}p,li{line-height:1.5}small{color:#425a6b}h4{margin:4px 0}a{color:#125a86}summary{cursor:pointer}</style></head><body><h1>WordPress : vérifications prioritaires</h1>'
    body += '<p><strong>' + _site_count(presentation["count"]) + ' à vérifier</strong> · bilan du ' + escape(_text(report.get("generated_at"))) + '</p>'
    body += '<p>Corpus clients : ' + str(presentation["role_counts"]["client"]) + ' · Sites d’agences : ' + str(presentation["role_counts"]["agency"]) + '.</p>'
    body += '<details><summary>Lire la méthode et les limites</summary><p>Un dossier peut porter les deux rôles et compte une seule fois.</p>'
    body += '<p>' + _site_count(presentation["single_url_sites"]) + ' avec une seule URL signalée. Les variantes et alias restent visibles ; plusieurs URL ne prouvent pas une panne générale.</p><ul>'
    body += ''.join('<li>' + escape(_text(item)) + '</li>' for item in list(report.get("limitations", [])) + _LIMITATIONS) + '</ul></details>'
    for group in presentation["groups"]:
        if group["category"] in {"other_public", "declared_maintenance"} and not group["canonical_site_ids"]:
            continue
        body += '<section><h2>' + escape(group["label"]) + ' (' + _site_count(len(group["canonical_site_ids"])) + ')</h2>'
        for canonical in group["canonical_site_ids"]:
            case, profile = cases[canonical], profiles[canonical]
            body += '<article><h3>' + ' / '.join(_link(site) for site in case["sites"]) + '</h3><p>'
            body += escape(profile["scope"]) + ' · ' + escape(_joined(_ROLES_UI.get(role, "Rôle non précisé") for role in case["roles"])) + '</p>'
            if profile["business_contexts"]:
                functions = _joined(item["function"] for context in profile["business_contexts"] for item in context["inferred_from"])
                body += '<p>Contexte de page déduit des URL et libellés publiés : ' + escape(functions) + '. Le fonctionnement du parcours reste à vérifier.</p>'
            body += ''.join(_proof_html(proof) for proof in case["wordpress"])
            body += ''.join(_signal_html(signal, observation_context) for signal in case["signals"]) + '</article>'
        body += '</section>'
    if not presentation["count"]:
        body += '<p>Aucun dossier strict dans cet instantané.</p>'
    body += '</body></html>'
    output = Path(output)
    atomic_write(output / "repairs.json", json.dumps(result, ensure_ascii=False, indent=2))
    atomic_write(output / "repairs.csv", _csv(sites_rows))
    atomic_write(output / "observations.csv", _csv(signal_rows))
    atomic_write(output / "index.html", body)
    return {"output": str(output), "version": VERSION, "generated_at": report.get("generated_at"),
            "presentation": presentation, "source_summary": deepcopy(report.get("summary", {})), "network_calls": 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, help="Instantané JSON strict déjà calculé")
    source.add_argument("--db", type=Path, help="Base ouverte exclusivement en lecture")
    parser.add_argument("--output", type=Path, default=Path("data/exports/repairs"))
    parser.add_argument("--max-age-hours", type=int, default=48)
    args = parser.parse_args(argv)
    from .storage import Store
    try:
        observation_context = None
        if args.input:
            checkpoint = json.loads(args.input.read_text())
        else:
            with Store(args.db or Path("data/triage.sqlite3"), readonly=True) as store:
                store.db.execute("BEGIN")
                checkpoint = wordpress_anomaly_report(store, max_age_hours=args.max_age_hours)
                observation_context = context_from_store(store, checkpoint)
                store.db.rollback()
        result = export_repair_report(checkpoint, args.output, observation_context=observation_context)
        print(json.dumps({"output": result["output"], "sites": result["presentation"]["count"],
                          "network_calls": 0}, ensure_ascii=False))
        return 0
    except (ValueError, OSError) as error:
        print(str(error))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
